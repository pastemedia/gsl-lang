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
