//! Pack whole contents entries. Insertions can change the width of a page
//! number, so measure again until the assumed continuation count is correct.
use super::{dimensions, get, metrics, navigation, set, Composer, DocumentAst, NodeAst};

pub(super) fn expand(doc: &mut DocumentAst, composer: &mut Composer) -> Result<(), String> {
    let Some(index) = doc
        .pages
        .iter()
        .position(|p| p.layers.iter().flat_map(|l| &l.nodes).any(paginated))
    else {
        return Ok(());
    };
    if doc
        .pages
        .iter()
        .flat_map(|p| &p.layers)
        .flat_map(|l| &l.nodes)
        .filter(|n| paginated(n))
        .count()
        != 1
    {
        return Err("Use one paginated contents frame per document".into());
    }
    let page = &doc.pages[index];
    let layer = page
        .layers
        .iter()
        .find(|l| l.nodes.iter().any(paginated))
        .unwrap();
    let frame = layer.nodes.iter().find(|n| paginated(n)).unwrap();
    let [width, height] = dimensions(frame)?;
    let capacity = (height / metrics(frame)?.1 + 1e-8) as usize;
    if width <= 0. || capacity == 0 {
        return Err("Contents must fit a line".into());
    }
    let mut shift = 0;
    let mut chunks: Vec<Vec<String>> = vec![];
    for attempt in 0..16 {
        chunks = vec![vec![]];
        let mut used = 0;
        for (title, page_number) in navigation::headings(doc)? {
            let number = page_number + if page_number > index + 1 { shift } else { 0 };
            let line = format!("{title}  ·  {number}");
            let count = composer.layout(frame, &line, width)?.starts.len();
            if count > capacity {
                return Err("A contents entry exceeds the frame".into());
            }
            if used + count > capacity {
                chunks.push(vec![]);
                used = 0;
            }
            chunks.last_mut().unwrap().push(line);
            used += count;
        }
        if chunks.len() == shift + 1 {
            break;
        }
        if attempt == 15 {
            return Err("Contents page count did not stabilize".into());
        }
        shift = chunks.len() - 1;
    }
    let mut extra = vec![];
    for (i, chunk) in chunks.iter().enumerate().skip(1) {
        let suffix = format!("__p{}", i + 1);
        let mut node = frame.clone();
        node.id.push_str(&suffix);
        finish(&mut node, chunk);
        extra.push(crate::PageAst {
            id: format!("{}{suffix}", page.id),
            props: page.props.clone(),
            layers: vec![crate::LayerAst {
                id: if layer.implicit {
                    layer.id.clone()
                } else {
                    format!("{}{suffix}", layer.id)
                },
                implicit: layer.implicit,
                is_plate: false,
                props: layer.props.clone(),
                nodes: vec![node],
            }],
        });
    }
    navigation::repeat_numbers(page, &mut extra);
    let original = doc.pages[index]
        .layers
        .iter_mut()
        .flat_map(|l| &mut l.nodes)
        .find(|n| paginated(n))
        .unwrap();
    finish(original, &chunks[0]);
    doc.pages.splice(index + 1..index + 1, extra);
    Ok(())
}

fn paginated(n: &NodeAst) -> bool {
    get(&n.props, "toc").is_some() && get(&n.props, "paginate") == Some("true")
}
fn finish(n: &mut NodeAst, entries: &[String]) {
    set(&mut n.props, "@toc", "true".into());
    n.props
        .retain(|p| !matches!(p.key.as_str(), "toc" | "paginate"));
    set(
        &mut n.props,
        "content",
        format!("\"{}\"", entries.join("\n")),
    );
}
