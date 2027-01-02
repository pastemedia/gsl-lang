use super::{content, get, set, DocumentAst, NodeAst};

#[derive(Default)]
struct References {
    sources: std::collections::HashMap<String, usize>,
    entries: Vec<String>,
}

fn collect(
    nodes: &mut [NodeAst],
    feet: &mut Vec<String>,
    ends: &mut Vec<String>,
    refs: &mut References,
) -> Result<(), String> {
    for n in nodes {
        for (key, list) in [("footnote", &mut *feet), ("endnote", &mut *ends)] {
            if let Some(raw) = get(&n.props, key) {
                let note = crate::string_content(raw);
                if note.trim().is_empty() || note == raw || note.contains('"') {
                    return Err(format!("Expected a quoted {key} on {}", n.id));
                }
                let number = list.len() + 1;
                list.push(format!("[{number}] {note}"));
                let marked = format!("\"{} [{number}]\"", content(n));
                set(&mut n.props, "content", marked);
                n.props.retain(|p| p.key != key);
            }
        }
        if let Some(raw) = get(&n.props, "cite") {
            let citation = crate::string_content(raw).trim();
            if !raw.starts_with('"') || citation.contains('"') || citation.is_empty() {
                return Err("Expected a quoted citation".into());
            }
            let number = *refs.sources.entry(citation.to_string()).or_insert_with(|| {
                let next = refs.entries.len() + 1;
                refs.entries.push(format!("[{next}] {citation}"));
                next
            });
            let title = format!("\"{} [{number}]\"", content(n));
            set(&mut n.props, "content", title);
            n.props.retain(|p| p.key != "cite");
        }
        collect(&mut n.children, feet, ends, refs)?;
    }
    Ok(())
}

pub(super) fn resolve(doc: &mut DocumentAst) -> Result<(), String> {
    let mut refs = References::default();
    let mut bibliography = None;
    let mut ends = vec![];
    let mut end_frame = None;
    for page in &mut doc.pages {
        let mut feet = vec![];
        for layer in &mut page.layers {
            collect(&mut layer.nodes, &mut feet, &mut ends, &mut refs)?;
        }
        let mut foot_frame = None;
        for frame in page.layers.iter_mut().flat_map(|l| &mut l.nodes) {
            if get(&frame.props, "footnotes").is_some() {
                if foot_frame.replace(frame).is_some() {
                    return Err("Duplicate footnotes frame".into());
                }
            } else if get(&frame.props, "bibliography").is_some() {
                if bibliography.replace(frame).is_some() {
                    return Err("Duplicate bibliography frame".into());
                }
            } else if get(&frame.props, "endnotes").is_some() && end_frame.replace(frame).is_some()
            {
                return Err("Duplicate endnotes frame".into());
            }
        }
        fill(foot_frame, feet, "footnotes")?;
    }
    fill(bibliography, refs.entries, "bibliography")?;
    fill(end_frame, ends, "endnotes")
}
fn fill(frame: Option<&mut NodeAst>, notes: Vec<String>, key: &str) -> Result<(), String> {
    if let Some(n) = frame {
        set(&mut n.props, "content", format!("\"{}\"", notes.join("\n")));
        n.props.retain(|p| p.key != key);
    } else if !notes.is_empty() {
        return Err(format!("Missing {key} frame"));
    }
    Ok(())
}

pub(in crate::lowering::adaptive) fn has_span_notes(doc: &DocumentAst) -> bool {
    fn contains(nodes: &[NodeAst]) -> bool {
        nodes.iter().any(|n| {
            (n.kind == "span" && get(&n.props, "footnote").is_some()) || contains(&n.children)
        })
    }
    doc.pages
        .iter()
        .flat_map(|p| &p.layers)
        .any(|l| contains(&l.nodes))
}

// A stable ordinal associates each span with its last visible fragment, even
// after linked-frame reflow, dictionary hyphenation and page duplication.
pub(in crate::lowering::adaptive) fn prepare(
    doc: &mut DocumentAst,
    numbers: &mut Vec<usize>,
) -> Result<Vec<String>, String> {
    fn visit(
        nodes: &mut [NodeAst],
        top: bool,
        numbers: &mut Vec<usize>,
        notes: &mut Vec<String>,
    ) -> Result<(), String> {
        for n in nodes {
            if let Some(raw) = get(&n.props, "footnote") {
                let text = crate::string_content(raw);
                if text == raw || text.contains('"') || text.trim().is_empty() {
                    return Err(format!("Expected a quoted footnote on {}", n.id));
                }
                if n.kind == "span" {
                    if content(n).trim().is_empty()
                        || ["cite", "endnote", "footnotes", "endnotes", "bibliography"]
                            .iter()
                            .any(|k| get(&n.props, k).is_some())
                    {
                        return Err("Use a single quoted footnote on a nonempty span".into());
                    }
                    let id = notes.len();
                    notes.push(text.to_owned());
                    if id == numbers.len() {
                        numbers.push(1);
                    }
                    let label = content(n);
                    let body = label.trim_end();
                    let marked =
                        format!("\"{body}\u{a0}[{}]{}\"", numbers[id], &label[body.len()..]);
                    set(&mut n.props, "content", marked);
                    set(&mut n.props, "@span-note", id.to_string());
                } else {
                    super::navigation::validate(n)?;
                    let text = text.to_owned();
                    set(&mut n.props, "@plain-note", text);
                }
                n.props.retain(|p| p.key != "footnote");
            }
            if get(&n.props, "footnotes").is_some() {
                super::navigation::validate(n)?;
                if !top {
                    return Err("Note collectors must be top-level frames".into());
                }
                n.props.retain(|p| p.key != "footnotes");
                set(&mut n.props, "@page-notes", "true".into());
            }
            visit(&mut n.children, false, numbers, notes)?;
        }
        Ok(())
    }
    let mut notes = vec![];
    for layer in doc.pages.iter_mut().flat_map(|p| &mut p.layers) {
        visit(&mut layer.nodes, true, numbers, &mut notes)?;
    }
    Ok(notes)
}

pub(in crate::lowering::adaptive) fn place(
    doc: &mut DocumentAst,
    composer: &mut super::Composer,
    notes: &[String],
    numbers: &mut Vec<usize>,
) -> Result<bool, String> {
    let mut actual = vec![0; notes.len()];
    let mut collections = vec![];
    for page in &mut doc.pages {
        let mut collector = None;
        let mut entries = vec![];
        let mut stack: Vec<_> = page
            .layers
            .iter_mut()
            .flat_map(|l| &mut l.nodes)
            .rev()
            .collect();
        while let Some(n) = stack.pop() {
            if get(&n.props, "@page-notes").is_some() {
                if collector.replace(n).is_some() {
                    return Err("Duplicate footnotes frame".into());
                }
                continue;
            }
            let number = entries.len() + 1;
            if let Some(key) = get(&n.props, "@span-note") {
                let id = key
                    .parse::<usize>()
                    .map_err(|_| "Invalid footnote reference")?;
                let text = notes.get(id).ok_or("Missing footnote")?;
                actual[id] = number;
                entries.push(format!("[{number}] {text}"));
                n.props.retain(|p| p.key != "@span-note");
            } else if let Some(text) = get(&n.props, "@plain-note") {
                entries.push(format!("[{number}] {text}"));
                let marked = format!("\"{} [{number}]\"", content(n));
                set(&mut n.props, "content", marked);
                n.props.retain(|p| p.key != "@plain-note");
                composer.finish(n)?;
            }
            stack.extend(n.children.iter_mut().rev());
        }
        collections.push((collector, entries, &page.id));
    }
    if actual.contains(&0) {
        return Err("Lost a styled footnote marker".into());
    }
    if actual != *numbers {
        *numbers = actual;
        return Ok(false);
    }
    for (collector, entries, page) in collections {
        if let Some(n) = collector {
            n.props.retain(|p| p.key != "@page-notes");
            set(
                &mut n.props,
                "content",
                format!("\"{}\"", entries.join("\n")),
            );
            composer.finish(n)?;
        } else if !entries.is_empty() {
            return Err(format!("Missing footnotes frame on {page}"));
        }
    }
    Ok(true)
}
