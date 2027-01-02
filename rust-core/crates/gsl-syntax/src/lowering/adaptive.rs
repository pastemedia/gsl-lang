use super::{
    frames, legacy,
    math::{self, Context},
    DocumentAst, NodeAst, Prop,
};
use crate::length_mm as length;
mod placement;
mod publishing;
pub use publishing::expand_reader_tables;
pub(crate) use publishing::Composer;
mod vector;

fn get<'a>(props: &'a [Prop], key: &str) -> Option<&'a str> {
    props
        .iter()
        .find(|p| p.key == key)
        .map(|p| p.value.as_str())
}
fn set(props: &mut Vec<Prop>, key: &str, value: String) {
    props.retain(|p| p.key != key);
    props.push(Prop {
        key: key.into(),
        value,
    });
}
fn pair(props: &[Prop], key: &str) -> Result<Option<[f64; 2]>, String> {
    let Some(raw) = get(props, key) else {
        return Ok(None);
    };
    let parts: Vec<_> = raw.split_whitespace().collect();
    let [a, b] = parts.as_slice() else {
        return Err(format!("Expected two lengths for {key}"));
    };
    let v = [length(a)?, length(b)?];
    if key == "size" && v.iter().any(|x| *x < 0.) {
        return Err("Negative size".into());
    }
    Ok(Some(v))
}
pub(crate) fn apply_variant(doc: &mut DocumentAst, v: NodeAst) -> Result<(), String> {
    fn find<'a>(nodes: &'a mut [NodeAst], id: &str) -> Option<&'a mut Vec<Prop>> {
        for n in nodes {
            if n.id == id {
                return Some(&mut n.props);
            }
            if let Some(p) = find(&mut n.children, id) {
                return Some(p);
            }
        }
        None
    }
    for p in v.props {
        set(&mut doc.props, &p.key, p.value)
    }
    for selector in v.children {
        let id = selector
            .kind
            .strip_prefix('#')
            .ok_or("Expected #id selector")?;
        if id.is_empty() || !selector.children.is_empty() || !selector.id.is_empty() {
            return Err("Invalid variant selector".into());
        }
        let mut target = None;
        for page in &mut doc.pages {
            if page.id == id {
                target = Some(&mut page.props);
                break;
            }
            for layer in &mut page.layers {
                if !layer.implicit && layer.id == id {
                    target = Some(&mut layer.props);
                    break;
                }
                target = find(&mut layer.nodes, id);
                if target.is_some() {
                    break;
                }
            }
            if target.is_some() {
                break;
            }
        }
        let props = target.ok_or_else(|| format!("Unknown variant target {id}"))?;
        for p in selector.props {
            set(props, &p.key, p.value)
        }
    }
    Ok(())
}

fn viewport(props: &mut [Prop], base: [f64; 2], seconds: f64) -> Result<[f64; 2], String> {
    for p in props.iter_mut() {
        p.value = math::rewrite(
            &p.value,
            Context {
                parent: None,
                viewport: base,
                seconds,
            },
            |_, _| Err("No frame here".into()),
        )?;
    }
    let size = pair(props, "size")?.unwrap_or(base);
    if size.contains(&0.) {
        return Err("Empty viewport".into());
    }
    Ok(size)
}
pub(crate) fn lower(doc: &mut DocumentAst, seconds: f64) -> Result<(), String> {
    lower_with_composer(doc, seconds, &mut Composer::default())
}

pub(crate) fn lower_with_composer(
    doc: &mut DocumentAst,
    seconds: f64,
    composer: &mut Composer,
) -> Result<(), String> {
    if !publishing::notes::has_span_notes(doc) {
        return layout_once(doc, seconds, composer);
    }
    // Page-local marker widths can change wrapping. Recompose from the
    // authored document, never from pages generated on the previous pass.
    let source = doc.clone();
    let mut numbers = vec![];
    for attempt in 0..8 {
        if attempt > 0 {
            doc.clone_from(&source);
        }
        let notes = publishing::notes::prepare(doc, &mut numbers)?;
        layout_once(doc, seconds, composer)?;
        if publishing::notes::place(doc, composer, &notes, &mut numbers)? {
            return Ok(());
        }
    }
    Err("Footnote numbering did not stabilize".into())
}

fn layout_once(doc: &mut DocumentAst, seconds: f64, composer: &mut Composer) -> Result<(), String> {
    let base = viewport(&mut doc.props, [210., 297.], seconds)?;
    for page in &mut doc.pages {
        let viewport = viewport(&mut page.props, base, seconds)?;
        for layer in &mut page.layers {
            let ctx = Context {
                parent: Some(viewport),
                viewport,
                seconds,
            };
            for prop in &mut layer.props {
                prop.value = math::rewrite(&prop.value, ctx, |_, _| {
                    Err("No sibling frame on layer".into())
                })?;
            }
            frames::resolve(&mut layer.nodes, Some(ctx))?;
            for n in &mut layer.nodes {
                lower_node(n, ctx, composer)?
            }
        }
    }
    composer.stories(doc)?;
    crate::validate_ids(doc)
}
fn validate_language(n: &NodeAst) -> Result<(), String> {
    if let Some(raw) = get(&n.props, "language") {
        let mut tag = crate::string_content(raw).split('-');
        let primary = tag.next().unwrap_or_default();
        if !raw.starts_with('"')
            || !raw.ends_with('"')
            || !(2..=8).contains(&primary.len())
            || !primary.bytes().all(|c| c.is_ascii_alphabetic())
            || tag.any(|s| {
                s.is_empty() || s.len() > 8 || !s.bytes().all(|c| c.is_ascii_alphanumeric())
            })
        {
            return Err("Expected a quoted language tag such as fr-CA".into());
        }
    }
    Ok(())
}
fn lower_node(n: &mut NodeAst, ctx: Context, composer: &mut Composer) -> Result<(), String> {
    publishing::navigation::validate(n)?;
    publishing::fit::validate(n)?;
    if let Some(raw) = get(&n.props, "reading-order") {
        if !raw.bytes().all(|b| b.is_ascii_digit())
            || !matches!(raw.parse::<u32>(), Ok(1..=1000000))
        {
            return Err("Expected integer reading-order from 1 to 1000000".into());
        }
    }
    validate_language(n)?;
    if matches!(n.kind.as_str(), "slot" | "span") {
        return Err(format!("Unexpected {}", n.kind));
    }
    let ctx = Context {
        parent: pair(&n.props, "size")?,
        ..ctx
    };
    if get(&n.props, "areas").is_some()
        && (n.kind != "group"
            || get(&n.props, "layout") != Some("grid")
            || get(&n.props, "combine").is_some())
    {
        return Err("Areas require a grid group".into());
    }
    frames::resolve(&mut n.children, Some(ctx))?;
    if n.kind == "text" {
        return composer.compose(n);
    }
    for child in &mut n.children {
        if child.kind == "text" && !child.children.is_empty() {
            frames::resolve(
                &mut child.children,
                Some(Context {
                    parent: pair(&child.props, "size")?,
                    ..ctx
                }),
            )?;
        }
        composer.measure(child)?
    }
    if get(&n.props, "layout").is_some() {
        placement::arrange(n, ctx.parent.ok_or("Layout needs a size")?, composer)?;
    } else {
        legacy::flow(n)?;
    }
    for child in &mut n.children {
        lower_node(child, ctx, composer)?
    }
    vector::lower(n)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{parse_document, parse_document_with_options};

    fn nodes(body: &str) -> Result<Vec<NodeAst>, String> {
        let mut doc = parse_document(&format!(
            "@version 0.8; document d {{size:100mm 60mm; page p {{ {body} }} }}"
        ))?;
        Ok(doc.pages.remove(0).layers.remove(0).nodes)
    }
    fn frame(n: &NodeAst) -> ([f64; 2], [f64; 2]) {
        (
            pair(&n.props, "at").unwrap().unwrap_or_default(),
            pair(&n.props, "size").unwrap().unwrap(),
        )
    }
    #[test]
    fn forward_dimensions_and_viewport() {
        let n = nodes(
            "rect a {width:calc((parent.width - b.width) / 2); height:min(50vh, 1in);}
            rect b {size:calc(2cm + 5mm * 2) max(1mm, 10vw);}",
        )
        .unwrap();
        assert_eq!(frame(&n[0]).1, [35., 25.4]);
        assert_eq!(frame(&n[1]).1, [30., 10.]);
    }
    #[test]
    fn anonymous_frames_are_independent() {
        let items =
            nodes("rect {width:30mm; height:10mm;} rect {width:40mm; height:20mm;}").unwrap();
        assert_eq!(frame(&items[0]).1, [30., 10.]);
        assert_eq!(frame(&items[1]).1, [40., 20.]);
    }
    #[test]
    fn rejects_invalid_frames() {
        for expr in [
            "calc(10mm + 2)",
            "calc(1mm * 2px)",
            "calc(10mm / 0)",
            "calc(a.width + 2mm)",
            "clamp(2mm, 3mm)",
            "calc(1mm - 2mm)",
            "tween(1mm,2mm,1,1)",
            "calc(missing.width)",
            "calc(2mm + )",
        ] {
            assert!(
                nodes(&format!("rect a {{width:{expr}; height:2mm;}}")).is_err(),
                "{expr}"
            );
        }
    }
    #[test]
    fn named_grid() {
        let n = nodes(
            r#"group grid {size:100mm 60mm; layout:grid;
            areas:"a a b" "c . b"; gap:2mm; rect b {} rect a {} rect c {} }"#,
        )
        .unwrap();
        let c = &n[0].children;
        assert_eq!(frame(&c[0]), ([68., 0.], [32., 60.]));
        assert_eq!(frame(&c[1]), ([0., 0.], [66., 29.]));
        assert_eq!(frame(&c[2]), ([0., 31.], [32., 29.]));
        for spec in [
            r#""a a" "b a""#,
            r#""a" "b b""#,
            r#""a .""#,
            r#""a b c""#,
            "a b",
            r#""a b"; columns: 3"#,
            r#""a b"; rows: 2"#,
        ] {
            assert!(nodes(&format!("group g {{size:100mm 60mm; layout:grid; areas:{spec}; rect a {{}} rect b {{}} }}")).is_err(), "{spec}");
        }
    }
    #[test]
    fn grid_and_nested_flex() {
        let n=nodes("group grid {size:100mm 60mm; layout:grid; columns:12mm 1fr 2fr; gap:2mm; rows:auto 1fr;
            rect a {size:12mm 10mm;} rect b {} group cell {layout:flex; justify:end; align:center; rect mark {size:5mm 4mm;}} rect e {} }").unwrap();
        let c = &n[0].children;
        assert_eq!(frame(&c[1]), ([14., 0.], [28., 10.]));
        assert_eq!(frame(&c[2].children[0]).0, [51., 3.]);
        assert_eq!(frame(&c[3]), ([0., 12.], [12., 48.]));
        for spec in ["0fr", "repeat(0,2fr)", "repeat(50000,1fr)", "120mm 1fr"] {
            assert!(nodes(&format!(
                "group g {{size:100mm 50mm; layout:grid; columns:{spec}; rect r {{}} }}"
            ))
            .is_err());
        }
    }
    #[test]
    fn flex_lines() {
        let row = |options: &str| {
            nodes(&format!(
                "group line {{size:100mm 40mm; layout:flex; gap:4mm; {options} }}"
            ))
            .unwrap()
            .remove(0)
            .children
        };
        let c =
            row("align:center; rect a {size:8mm 10mm; grow:1;} rect b {size:8mm 20mm; grow:3;}");
        assert_eq!(frame(&c[1]), ([32., 10.], [68., 20.]));
        let c = row("direction:row-reverse; rect a {size:80mm 10mm;} rect b {size:40mm 10mm;}");
        assert_eq!(frame(&c[0]), ([36., 0.], [64., 10.]));
        let c = row("wrap:wrap; rect a {size:80mm 10mm;} rect b {size:40mm 10mm;}");
        assert_eq!(frame(&c[1]).0, [0., 14.]);
    }
    #[test]
    fn component_slots_and_scoped_frames() {
        let src="@version 0.8; @component Card(w) {rect bg {size:calc(w * 2) 10mm;} slot icon {} rect next {left:bg.right;}}
        document d {page p {instance card {component:Card; w:20mm; slot icon {rect shape {size:2mm 2mm;}} }}}";
        let doc = parse_document(src).unwrap();
        let c = &doc.pages[0].layers[0].nodes[0].children;
        assert_eq!(c[1].children[0].id, "card__shape");
        assert_eq!(frame(&c[0]).1, [40., 10.]);
        assert_eq!(pair(&c[2].props, "at").unwrap(), Some([40., 0.]));
        assert!(parse_document(&src.replace("slot icon {rect", "slot typo {rect")).is_err());
    }
    #[test]
    fn sampled_angles_and_percentages() {
        let doc=parse_document_with_options("@version 0.8; document d {page p { rect box {rotate:tween(0deg,90deg,0,2);opacity:tween(10%,50%,0,2);} }}",None,1.).unwrap();
        let props = &doc.pages[0].layers[0].nodes[0].props;
        assert_eq!(get(props, "rotate"), Some("45deg"));
        assert_eq!(get(props, "opacity"), Some("30%"));
        assert!(nodes("rect box { rotate:tween(0deg,1rad,0,2); }").is_err());
    }
    #[test]
    fn invalid_options_and_unsupported_composition() {
        let src = "@version 0.8; document d {}";
        assert!(parse_document_with_options(src, Some("typo"), 0.).is_err());
        assert!(parse_document_with_options(src, None, f64::NAN).is_err());
        assert!(parse_document("@version 0.7; @variant square {} document d {}").is_err());
        assert!(nodes("group g {combine:union; circle a {} circle b {}}").is_err());
        assert!(nodes("text t {direction:row; span a {content:\"hello\";}}").is_err());
    }
}
