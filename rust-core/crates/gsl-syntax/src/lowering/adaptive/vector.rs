//! Resolve outlines in group-local millimetres. Preserve exact nested circles.
use super::{get, length, pair, set, NodeAst};
use i_overlay::{
    core::{fill_rule::FillRule, overlay_rule::OverlayRule},
    float::single::SingleFloatOverlay,
};
use kurbo::{flatten, Affine, BezPath, PathEl, RoundedRect, Shape};

fn circle(n: &NodeAst) -> Result<[f64; 3], String> {
    if n.kind != "circle" || get(&n.props, "rotate").is_some() {
        return Err("Expected unrotated circle".into());
    }
    let [x, y] = pair(&n.props, "at")?.unwrap_or_default();
    let r = length(get(&n.props, "radius").ok_or("Missing radius")?)?;
    if r <= 0. {
        return Err("Invalid radius".into());
    }
    Ok([x, y, r])
}
fn oval(x: f64, y: f64, rx: f64, ry: f64, reverse: bool) -> String {
    let sweep = u8::from(!reverse);
    let left = x - rx;
    let right = x + rx;
    format!("M {left} {y} A {rx} {ry} 0 1 {sweep} {right} {y} A {rx} {ry} 0 1 {sweep} {left} {y} Z")
}
fn outline(n: &NodeAst) -> Result<String, String> {
    if get(&n.props, "rotate").is_some() {
        return Err("Rotate the mask instead of its outline".into());
    }
    let [x, y] = pair(&n.props, "at")?.unwrap_or_default();
    match n.kind.as_str() {
        "circle" => {
            let [x, y, r] = circle(n)?;
            Ok(oval(x, y, r, r, false))
        }
        "ellipse" | "rect" => {
            let [w, h] = pair(&n.props, "size")?.ok_or("Missing mask size")?;
            if w <= 0. || h <= 0. {
                return Err("Empty mask".into());
            }
            if n.kind == "ellipse" {
                Ok(oval(x + w / 2., y + h / 2., w / 2., h / 2., false))
            } else if get(&n.props, "radius").is_none() {
                Ok(format!("M {x} {y} h {w} v {h} h -{w} Z"))
            } else {
                let radius = length(get(&n.props, "radius").unwrap())?;
                if radius < 0. {
                    return Err("Negative corner radius".into());
                }
                Ok(RoundedRect::new(x, y, x + w, y + h, radius)
                    .to_path(TOLERANCE)
                    .to_svg())
            }
        }
        "path" => {
            let d = get(&n.props, "d")
                .ok_or("Missing path data")?
                .trim_matches('"');
            let path = BezPath::from_svg(d).map_err(|_| "Invalid SVG path")?;
            if path.is_empty() || !path.is_finite() {
                return Err("Empty or invalid path".into());
            }
            Ok((Affine::translate((x, y)) * path).to_svg())
        }
        _ => Err("Unsupported native mask outline".into()),
    }
}
pub(super) fn lower(n: &mut NodeAst) -> Result<(), String> {
    match (n.kind.as_str(), get(&n.props, "combine")) {
        ("mask", None) if n.children.len() >= 2 => {
            let clip = outline(&n.children.remove(0))?;
            set(&mut n.props, "@clip", clip);
            n.kind = "group".into();
        }
        ("mask", _) => return Err("Expected mask outline and artwork".into()),
        ("group", Some(op)) if n.children.len() >= 2 => {
            let path = combine(&n.children, op)?;
            n.props.retain(|p| p.key != "combine");
            set(&mut n.props, "d", path);
            n.kind = "path".into();
            n.children.clear();
        }
        (_, Some(_)) => return Err("Unsupported native boolean operation".into()),
        _ => (),
    }
    Ok(())
}

const TOLERANCE: f64 = 0.001;
type Contours = Vec<Vec<[f64; 2]>>;

pub(super) fn contours(node: &NodeAst) -> Result<Contours, String> {
    let path = BezPath::from_svg(&outline(node)?).map_err(|_| "Invalid outline")?;
    if !path.is_finite()
        || path.elements().len() > 100_000
        || path
            .bounding_box()
            .abs()
            .width()
            .max(path.bounding_box().abs().height())
            > 1e6
    {
        return Err("Invalid or excessive outline".into());
    }
    let mut result = Vec::new();
    let mut line = Vec::new();
    flatten(path, TOLERANCE, |el| match el {
        PathEl::MoveTo(p) => {
            if line.len() >= 3 {
                result.push(std::mem::take(&mut line))
            }
            line.clear();
            line.push([p.x, p.y]);
        }
        PathEl::LineTo(p) => line.push([p.x, p.y]),
        _ => {}
    });
    if line.len() >= 3 {
        result.push(line)
    }
    if result.is_empty() {
        return Err("Empty vector operand".into());
    }
    Ok(result)
}

fn combine(nodes: &[NodeAst], op: &str) -> Result<String, String> {
    let rule = match op {
        "union" => OverlayRule::Union,
        "intersection" => OverlayRule::Intersect,
        "difference" => OverlayRule::Difference,
        "xor" => OverlayRule::Xor,
        _ => return Err(format!("Unknown boolean operation {op}")),
    };
    if op == "difference" && nodes.len() == 2 && nodes.iter().all(|n| n.kind == "circle") {
        let [x, y, r] = circle(&nodes[0])?;
        let [a, b, s] = circle(&nodes[1])?;
        if (x - a).hypot(y - b) + s <= r && s < r {
            return Ok(format!(
                "{} {}",
                oval(x, y, r, r, false),
                oval(a, b, s, s, true)
            ));
        }
    }
    let mut paths = contours(&nodes[0])?;
    for child in &nodes[1..] {
        let other = contours(child)?;
        paths = paths
            .overlay(&other, rule, FillRule::NonZero)
            .into_iter()
            .flatten()
            .collect();
    }
    let mut path = BezPath::new();
    for contour in paths {
        for (i, [x, y]) in contour.into_iter().enumerate() {
            if i == 0 {
                path.move_to((x, y))
            } else {
                path.line_to((x, y))
            }
        }
        path.close_path();
    }
    Ok(path.to_svg())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::parse_document;

    fn path(body: &str) -> BezPath {
        let src = format!("@version 0.8; document d {{ page p {{group g {{ {body} }} }} }}");
        let doc = parse_document(&src).unwrap();
        let n = &doc.pages[0].layers[0].nodes[0];
        assert_eq!(n.kind, "path");
        BezPath::from_svg(get(&n.props, "d").unwrap()).unwrap()
    }

    #[test]
    fn boolean_coverage() {
        for (op, expected) in [
            ("union", [true, true, true]),
            ("intersection", [false, true, false]),
            ("difference", [true, false, false]),
            ("xor", [true, false, true]),
        ] {
            let shape=path(&format!("combine:{op}; rect a {{size:10mm 10mm;}} path b {{ at:5mm 0mm; d:\"M0 0h10v10h-10Z\"; }}"));
            assert_eq!(
                [2., 7., 12.].map(|x| shape.contains((x, 5.).into())),
                expected,
                "{op}"
            );
        }
    }
    #[test]
    fn mixed_holes_and_empty_results() {
        let shape=path("combine:difference; rect a {size:30mm 20mm;radius:3mm;} circle b {at:10mm 10mm;radius:5mm;} ellipse c {at:20mm 6mm;size:6mm 8mm;}");
        assert_eq!(
            [2., 10., 17., 23.].map(|x| shape.contains((x, 10.).into())),
            [true, false, true, false]
        );
        assert!(!shape.contains((0.1, 0.1).into()));
        assert!(path(
            "combine:intersection; rect a {size:10mm 10mm;} rect b {at:20mm 0mm;size:10mm 10mm;}"
        )
        .is_empty());
    }
}
