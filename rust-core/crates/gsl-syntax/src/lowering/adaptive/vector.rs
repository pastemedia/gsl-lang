//! Native vector subset. Reverse a contained inner contour for nonzero winding.
use super::{get, length, pair, set, NodeAst};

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
                Err("Rounded masks require compiled GIR".into())
            }
        }
        "path" if x == 0. && y == 0. => get(&n.props, "d")
            .map(|d| d.trim_matches('"').to_owned())
            .filter(|s| !s.is_empty())
            .ok_or("Empty mask path".into()),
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
        ("group", Some("difference")) if n.children.len() == 2 => {
            let [x, y, r] = circle(&n.children[0])?;
            let [a, b, s] = circle(&n.children[1])?;
            if (x - a).hypot(y - b) + s > r {
                return Err("Native difference requires a contained circle".into());
            }
            let path = format!("{} {}", oval(x, y, r, r, false), oval(a, b, s, s, true));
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
