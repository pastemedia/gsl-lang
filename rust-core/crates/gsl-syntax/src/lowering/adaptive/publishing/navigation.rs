//! Resolve generated text after pagination and before final text measurement.
use super::{content, get, set, transformed, DocumentAst, HashMap, NodeAst};

const FIELDS: [&str; 13] = [
    "index-list",
    "cite",
    "bibliography",
    "footnote",
    "footnotes",
    "endnote",
    "endnotes",
    "heading-level",
    "toc",
    "page-number",
    "page-ref",
    "title-ref",
    "running-heading",
];

pub(in crate::lowering::adaptive) fn validate(n: &NodeAst) -> Result<(), String> {
    let has = |key: &str| get(&n.props, key).is_some();
    if let Some(raw) = get(&n.props, "link-description") {
        let text = crate::string_content(raw);
        if !has("href") || raw == text || text.trim().is_empty() || text.contains('"') {
            return Err("Expected a nonempty quoted link-description with href".into());
        }
    }
    if let Some(raw) = get(&n.props, "href") {
        if n.kind != "text"
            || has("page-ref")
            || has("title-ref")
            || has("toc")
            || !raw.starts_with('"')
            || !raw.ends_with('"')
            || crate::string_content(raw).contains('"')
        {
            return Err("Use a quoted href on text without page-ref, title-ref or toc".into());
        }
    }
    if let Some(raw) = get(&n.props, "index-term") {
        let term = crate::string_content(raw);
        if n.kind != "text"
            || raw == term
            || term.trim().is_empty()
            || term.contains(['"', '\n', '\r'])
            || has("index-list")
            || has("columns")
            || has("next-frame")
            || !n.children.is_empty()
        {
            return Err("Use a single quoted index-term on a plain text frame".into());
        }
    }
    let count = FIELDS.iter().filter(|key| has(key)).count();
    if count == 0 {
        return Ok(());
    }
    if count != 1
        || n.kind != "text"
        || !n.children.is_empty()
        || has("columns")
        || has("next-frame")
        || (get(&n.props, "paginate") == Some("true")
            && !has("toc")
            && !has("endnotes")
            && !has("bibliography"))
    {
        return Err(format!(
            "Use one publishing field on a plain, unlinked text frame ({})",
            n.id
        ));
    }
    if let Some(level) = get(&n.props, "heading-level") {
        if !matches!(level, "1" | "2" | "3" | "4" | "5" | "6") || content(n).trim().is_empty() {
            return Err(format!(
                "Expected heading-level 1 through 6 and a title on {}",
                n.id
            ));
        }
    }
    if let Some(raw) = get(&n.props, "running-heading") {
        level(raw)?;
    }
    if let Some(value) = get(&n.props, "toc")
        .or_else(|| get(&n.props, "index-list"))
        .or_else(|| get(&n.props, "bibliography"))
        .or_else(|| get(&n.props, "footnotes"))
        .or_else(|| get(&n.props, "endnotes"))
    {
        if value != "true" || !content(n).is_empty() {
            return Err("Use true on an empty collection frame".into());
        }
    }
    Ok(())
}

pub(super) fn repeat_numbers(source: &crate::PageAst, extra: &mut [crate::PageAst]) {
    for (i, page) in extra.iter_mut().enumerate() {
        let suffix = format!("__p{}", i + 2);
        let has_notes = page
            .layers
            .iter()
            .flat_map(|l| &l.nodes)
            .flat_map(|n| &n.children)
            .any(|c| get(&c.props, "@span-note").is_some());
        for layer in &source.layers {
            let mut numbers = layer
                .nodes
                .iter()
                .filter(|n| {
                    get(&n.props, "page-number").is_some()
                        || get(&n.props, "running-heading").is_some()
                        || (has_notes && get(&n.props, "@page-notes").is_some())
                })
                .map(|n| {
                    let mut copy = n.clone();
                    copy.id.push_str(&suffix);
                    copy
                })
                .peekable();
            if numbers.peek().is_none() {
                continue;
            }
            let id = if layer.implicit {
                layer.id.clone()
            } else {
                format!("{}{suffix}", layer.id)
            };
            if let Some(existing) = page.layers.iter_mut().find(|l| l.id == id) {
                existing.nodes.extend(numbers);
            } else {
                page.layers.push(crate::LayerAst {
                    id,
                    implicit: layer.implicit,
                    is_plate: layer.is_plate,
                    props: layer.props.clone(),
                    nodes: numbers.collect(),
                });
            }
        }
    }
}

fn level(raw: &str) -> Result<usize, String> {
    match raw {
        "1" | "2" | "3" | "4" | "5" | "6" => Ok((raw.as_bytes()[0] - b'1') as usize),
        _ => Err("Expected a heading level from 1 through 6".into()),
    }
}

struct Heading {
    page: usize,
    id: String,
    depth: usize,
    title: String,
}

fn collect_headings(doc: &DocumentAst) -> Result<Vec<Heading>, String> {
    let mut result = vec![];
    for (i, page) in doc.pages.iter().enumerate() {
        let mut stack: Vec<_> = page
            .layers
            .iter()
            .rev()
            .flat_map(|l| l.nodes.iter().rev())
            .collect();
        while let Some(n) = stack.pop() {
            if let Some(raw) = get(&n.props, "heading-level") {
                result.push(Heading {
                    page: i + 1,
                    id: n.id.clone(),
                    depth: level(raw)?,
                    title: transformed(n)
                        .split_whitespace()
                        .collect::<Vec<_>>()
                        .join(" "),
                });
            }
            stack.extend(n.children.iter().rev());
        }
    }
    Ok(result)
}

impl Heading {
    fn indented(&self) -> String {
        format!("{}{}", "  ".repeat(self.depth), self.title)
    }
}

pub(super) fn headings(doc: &DocumentAst) -> Result<Vec<(String, usize)>, String> {
    Ok(collect_headings(doc)?
        .iter()
        .map(|h| (h.indented(), h.page))
        .collect())
}

pub(super) fn number_headings(doc: &mut DocumentAst) -> Result<(), String> {
    match get(&doc.props, "number-headings") {
        None | Some("false") => return Ok(()),
        Some("true") => (),
        _ => return Err("Expected number-headings: true or false".into()),
    }
    let mut counts = [0usize; 6];
    for layer in doc.pages.iter_mut().flat_map(|p| &mut p.layers) {
        let mut stack: Vec<_> = layer.nodes.iter_mut().rev().collect();
        while let Some(n) = stack.pop() {
            if let Some(raw) = get(&n.props, "heading-level") {
                let depth = level(raw)?;
                if depth > 0 && counts[depth - 1] == 0 {
                    return Err("Numbered headings cannot skip levels".into());
                }
                counts[depth] += 1;
                counts[depth + 1..].fill(0);
                let label = counts[..=depth]
                    .iter()
                    .map(usize::to_string)
                    .collect::<Vec<_>>()
                    .join(".");
                let title = format!("\"{label} {}\"", content(n));
                set(&mut n.props, "content", title);
            }
            stack.extend(n.children.iter_mut().rev());
        }
    }
    Ok(())
}

pub(super) fn resolve(doc: &mut DocumentAst) -> Result<(), String> {
    let total = doc.pages.len();
    let mut targets = HashMap::new();
    let mut terms = std::collections::BTreeMap::new();
    for (i, page) in doc.pages.iter().enumerate() {
        targets.insert(page.id.clone(), i + 1);
        let mut nodes: Vec<_> = page.layers.iter().flat_map(|l| &l.nodes).collect();
        while let Some(n) = nodes.pop() {
            if let Some(raw) = get(&n.props, "index-term") {
                let term = crate::string_content(raw).trim();
                terms
                    .entry((term.to_lowercase(), term.to_owned()))
                    .or_insert_with(std::collections::BTreeSet::new)
                    .insert(i + 1);
            }
            if !n.id.is_empty() {
                targets.insert(n.id.clone(), i + 1);
            }
            nodes.extend(&n.children);
        }
    }
    let index = terms
        .into_iter()
        .map(|((_, term), pages)| {
            let list = pages
                .into_iter()
                .map(|p| p.to_string())
                .collect::<Vec<_>>()
                .join(", ");
            format!("{term}  ·  {list}")
        })
        .collect::<Vec<_>>()
        .join("\n");
    let headings = collect_headings(doc)?;
    let titles: HashMap<_, _> = headings.iter().map(|h| (h.id.as_str(), h)).collect();
    let toc = headings
        .iter()
        .map(|h| format!("{}  ·  {}", h.indented(), h.page))
        .collect::<Vec<_>>()
        .join("\n");
    let mut running = [None; 6];
    let mut pending = headings.iter().peekable();
    for (i, page) in doc.pages.iter_mut().enumerate() {
        while let Some(h) = pending.next_if(|h| h.page == i + 1) {
            running[h.depth] = Some(h.title.as_str());
            running[h.depth + 1..].fill(None);
        }
        let mut stack: Vec<_> = page.layers.iter_mut().flat_map(|l| &mut l.nodes).collect();
        while let Some(n) = stack.pop() {
            if get(&n.props, "bibliography").is_some()
                || get(&n.props, "footnotes").is_some()
                || get(&n.props, "endnotes").is_some()
            {
                return Err("Note collectors must be top-level frames".into());
            }
            if let Some(level) = get(&n.props, "heading-level").map(str::to_owned) {
                set(&mut n.props, "@bookmark", level);
            }
            if let Some(raw) = get(&n.props, "href") {
                let value = crate::string_content(raw);
                if let Some(id) = value.strip_prefix('#') {
                    let target = targets
                        .get(id)
                        .ok_or_else(|| format!("Unknown link target {id}"))?;
                    set(&mut n.props, "@link-page", target.to_string());
                } else {
                    if !crate::valid_web_link(value) {
                        return Err("Expected an HTTP or HTTPS link".into());
                    }
                    let url = value.to_string();
                    set(&mut n.props, "@uri", url);
                }
                n.props.retain(|p| p.key != "href");
            }
            let generated = if get(&n.props, "index-list").is_some() {
                Some(index.clone())
            } else if get(&n.props, "toc").is_some() {
                set(&mut n.props, "@toc", "true".into());
                Some(toc.clone())
            } else if let Some(raw) = get(&n.props, "running-heading") {
                running[level(raw)?].map(str::to_owned)
            } else if let Some(target) = get(&n.props, "title-ref") {
                let h = titles
                    .get(target)
                    .ok_or_else(|| format!("Expected heading ID for title-ref '{target}'"))?;
                set(&mut n.props, "@link-page", h.page.to_string());
                Some(h.title.clone())
            } else if let Some(target) = get(&n.props, "page-ref") {
                let number = targets
                    .get(target)
                    .ok_or_else(|| format!("Unknown page-ref target '{target}' on {}", n.id))?;
                set(&mut n.props, "@link-page", number.to_string());
                Some(number.to_string())
            } else if let Some(style) = get(&n.props, "page-number") {
                Some(match style {
                    "current" => (i + 1).to_string(),
                    "total" => total.to_string(),
                    "both" => format!("{} / {total}", i + 1),
                    _ => return Err("Expected page-number current, total or both".into()),
                })
            } else {
                None
            };
            if let Some(value) = generated {
                let text = format!("\"{}{value}\"", content(n));
                set(&mut n.props, "content", text);
            }
            n.props.retain(|p| !FIELDS.contains(&p.key.as_str()));
            stack.extend(&mut n.children);
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use crate::parse_document;
    #[test]
    fn invalid_fields_are_diagnostics() {
        for props in [
            r#"href:"javascript:alert(1)";"#,
            r##"href:"#bad";"##,
            r#"footnote:"missing";"#,
            r#"href:"https://example.org" "bad";"#,
            r#"endnote:"missing";"#,
            "title-ref:t;",
            "running-heading:7;",
            "heading-level:0;",
            "heading-level:7;",
            "page-ref:missing;",
            "page-number:bad;",
            "toc:true;content:\"manual\";",
            "page-number:both;paginate:true;",
        ] {
            let source = format!(
                "@version 0.8; document d {{page p {{text t {{size:50mm 20mm;{props}}}}}}}"
            );
            assert!(parse_document(&source).is_err(), "{props}");
        }
    }
    #[test]
    fn references_follow_component_instances() {
        let doc=parse_document(r#"@version 0.8;
        @component Card(w) {rect marker {size:w 5mm;} text label {size:30mm 10mm;page-ref:marker;}}
        document d {page one {instance a {component:Card;w:10mm;}} page two {instance b {component:Card;w:10mm;}}}"#).unwrap();
        assert_eq!(
            super::content(&doc.pages[1].layers[0].nodes[0].children[1]),
            "2"
        );
    }
}
