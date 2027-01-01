//! Shared parsing and SVG definitions for source and typed GIR paints.
use super::{interchange::color, prop_val, read_gir::paint, xml_escape, NodeAst};
use serde_json::{json, Value};
use std::fmt::Write;

/// The native parser separates punctuation with spaces. Only split arguments
/// outside nested colour calls and quoted ink names.
pub(super) fn arguments(s: &str) -> Option<Vec<&str>> {
    let mut args = Vec::new();
    let mut depth = 0usize;
    let mut quoted = false;
    let mut start = 0;
    for (i, ch) in s.char_indices() {
        match ch {
            '"' => quoted = !quoted,
            _ if quoted => (),
            '(' => depth += 1,
            ')' => depth = depth.checked_sub(1)?,
            ',' if depth == 0 => {
                args.push(s[start..i].trim());
                start = i + 1;
            }
            _ => (),
        }
    }
    if quoted || depth != 0 {
        return None;
    }
    args.push(s[start..].trim());
    Some(args)
}

pub(super) fn gradient(n: &NodeAst) -> Option<Value> {
    if let Some(data) = prop_val(n, "@gradient") {
        return serde_json::from_str(data).ok();
    }
    let (name, body) = prop_val(n, "fill")?.split_once('(')?;
    let kind = match name.trim() {
        "linear-gradient" => "linear",
        "radial-gradient" => "radial",
        _ => return None,
    };
    let args = arguments(body.strip_suffix(')')?)?;
    let mut angle = 180.;
    let mut colors = args.as_slice();
    if kind == "linear" {
        let first = *args.first()?;
        if let Some(rad) = first.strip_suffix("rad") {
            angle = rad.parse::<f64>().ok()?.to_degrees();
            colors = &args[1..];
        } else if let Ok(deg) = first.trim_end_matches("deg").parse::<f64>() {
            angle = deg;
            colors = &args[1..];
        }
    }
    if colors.len() < 2 || !angle.is_finite() {
        return None;
    }
    let stops = colors
        .iter()
        .enumerate()
        .map(|(i, c)| Some(json!({"offset":i as f64/(colors.len()-1) as f64,"color":color(c)?})))
        .collect::<Option<Vec<_>>>()?;
    Some(json!({"kind":kind,"angle_deg":angle,"stops":stops}))
}

pub(super) fn shadow(n: &NodeAst) -> Option<Value> {
    if let Some(data) = prop_val(n, "@shadow") {
        return serde_json::from_str(data).ok();
    }
    let mut args = prop_val(n, "shadow")?.split_whitespace();
    let dx = gsl_syntax::length_mm(args.next()?).ok()?;
    let dy = gsl_syntax::length_mm(args.next()?).ok()?;
    let blur = gsl_syntax::length_mm(args.next()?).ok()?.max(0.);
    let raw = args.collect::<Vec<_>>().join(" ");
    let ink = if raw.is_empty() {
        json!({"space":"rgb","channels":[0,0,0],"alpha":0.35})
    } else {
        color(&raw)?
    };
    Some(json!({"dx_mm":dx,"dy_mm":dy,"blur_mm":blur,"color":ink}))
}

fn alpha(v: &Value) -> Result<f64, String> {
    match v.get("alpha") {
        None => Ok(1.),
        Some(a) => a
            .as_f64()
            .filter(|v| (0.0..=1.0).contains(v))
            .ok_or_else(|| "Invalid paint opacity".into()),
    }
}

pub(super) fn preview(v: &Value) -> Result<String, String> {
    let raw = paint(v)?;
    Ok(super::cmyk_preview(&raw).unwrap_or(raw))
}

pub(super) fn gradient_def(id: &str, g: &Value) -> Result<String, String> {
    let id = xml_escape(id);
    let kind = g["kind"].as_str().ok_or("Missing gradient type")?;
    let mut out = match kind {
        "linear" => {
            let angle = (g["angle_deg"].as_f64().unwrap_or(180.) - 90.).to_radians();
            let (dx, dy) = (50. * angle.cos(), 50. * angle.sin());
            format!(
                r#"    <linearGradient id="grad_{id}" x1="{:.1}%" y1="{:.1}%" x2="{:.1}%" y2="{:.1}%">"#,
                50. - dx,
                50. - dy,
                50. + dx,
                50. + dy
            )
        }
        "radial" => format!(r#"    <radialGradient id="grad_{id}" cx="50%" cy="50%" r="50%">"#),
        _ => return Err("Unknown gradient type".into()),
    };
    let stops = g["stops"]
        .as_array()
        .filter(|s| s.len() >= 2)
        .ok_or("Expected two or more stops")?;
    let mut previous = 0.;
    for stop in stops {
        let offset = stop["offset"]
            .as_f64()
            .filter(|x| (previous..=1.).contains(x))
            .ok_or("Invalid gradient stop offset")?;
        previous = offset;
        let col = &stop["color"];
        let _ = write!(
            out,
            "\n      <stop offset=\"{:.4}%\" stop-color=\"{}\" stop-opacity=\"{:.3}\" />",
            offset * 100.,
            preview(col)?,
            alpha(col)?
        );
    }
    let _ = writeln!(out, "\n    </{kind}Gradient>");
    Ok(out)
}

pub(super) fn shadow_def(id: &str, s: &Value) -> Result<String, String> {
    let dx = s["dx_mm"].as_f64().ok_or("Invalid shadow x offset")?;
    let dy = s["dy_mm"].as_f64().ok_or("Invalid shadow y offset")?;
    let blur = s["blur_mm"]
        .as_f64()
        .filter(|b| *b >= 0.)
        .ok_or("Invalid blur")?
        / 2.;
    let col = &s["color"];
    Ok(format!("    <filter id=\"shd_{}\" x=\"-30%\" y=\"-30%\" width=\"160%\" height=\"160%\"><feDropShadow dx=\"{dx:.3}\" dy=\"{dy:.3}\" stdDeviation=\"{blur:.3}\" flood-color=\"{}\" flood-opacity=\"{:.3}\" /></filter>\n",xml_escape(id),preview(col)?,alpha(col)?))
}

pub(super) fn validate(n: &NodeAst) -> Result<(), String> {
    if prop_val(n, "fill")
        .is_some_and(|v| v.starts_with("linear-gradient") || v.starts_with("radial-gradient"))
        && gradient(n).is_none()
    {
        return Err(format!("Invalid gradient on {}", n.id));
    }
    if prop_val(n, "shadow").is_some() && shadow(n).is_none() {
        return Err(format!("Invalid shadow on {}", n.id));
    }
    n.children.iter().try_for_each(validate)
}

pub(super) fn collect(n: &NodeAst, defs: &mut Vec<String>) -> Result<(), String> {
    if let Some(g) = gradient(n) {
        defs.push(gradient_def(&n.id, &g)?);
    } else if prop_val(n, "fill")
        .is_some_and(|v| v.starts_with("linear-gradient") || v.starts_with("radial-gradient"))
    {
        return Err(format!("Invalid gradient on {}", n.id));
    }
    if let Some(s) = shadow(n) {
        defs.push(shadow_def(&n.id, &s)?);
    } else if prop_val(n, "shadow").is_some() {
        return Err(format!("Invalid shadow on {}", n.id));
    }
    for child in &n.children {
        collect(child, defs)?;
    }
    Ok(())
}
pub(super) fn named(name: &str) -> Option<Value> {
    let key = name.to_ascii_lowercase();
    let channels = match key.as_str() {
        "foil-gold" => [0.0, 28.0, 88.0, 12.0],
        "foil-silver" => [12.0, 8.0, 8.0, 24.0],
        "foil-rose" => [0.0, 48.0, 42.0, 12.0],
        "foil-copper" => [0.0, 56.0, 84.0, 18.0],
        "uv-varnish" => [10.0, 0.0, 0.0, 0.0],
        "white-ink" => [0.0, 0.0, 0.0, 0.0],
        "die-cut" => [0.0, 100.0, 0.0, 0.0],
        "crease" => [100.0, 0.0, 100.0, 0.0],
        "emboss" => [0.0, 100.0, 100.0, 0.0],
        "reflex-blue" => [100.0, 88.0, 0.0, 8.0],
        "warm-red" => [0.0, 82.0, 86.0, 0.0],
        "safety-orange" => [0.0, 72.0, 100.0, 0.0],
        "emerald" => [85.0, 0.0, 78.0, 12.0],
        "royal-purple" => [72.0, 96.0, 0.0, 0.0],
        "slate-ink" => [35.0, 24.0, 20.0, 55.0],
        "rich-black" => [40.0, 30.0, 30.0, 100.0],
        "kraft" => [0.0, 22.0, 46.0, 24.0],
        "ivory" => [2.0, 3.0, 9.0, 0.0],
        _ => {
            let (channels, alpha) = match key.as_str() {
                "black" => ([0, 0, 0], 1.0),
                "white" => ([255, 255, 255], 1.0),
                "red" => ([220, 38, 38], 1.0),
                "green" => ([22, 163, 74], 1.0),
                "blue" => ([37, 99, 235], 1.0),
                "yellow" => ([234, 179, 8], 1.0),
                "cyan" => ([6, 182, 212], 1.0),
                "magenta" => ([219, 39, 119], 1.0),
                "gray" => ([107, 114, 128], 1.0),
                "grey" => ([107, 114, 128], 1.0),
                "lightgray" => ([229, 231, 235], 1.0),
                "darkgray" => ([55, 65, 81], 1.0),
                "navy" => ([30, 58, 138], 1.0),
                "gold" => ([217, 119, 6], 1.0),
                "cream" => ([250, 248, 243], 1.0),
                "transparent" => ([0, 0, 0], 0.0),
                _ => return None,
            };
            return Some(json!({"space":"rgb","channels":channels,"alpha":alpha}));
        }
    };
    let fallback = rgb(&json!({"space":"cmyk","channels":channels}))?;
    Some(
        json!({"space":"spot","channels":channels,"ink_name":key,"tint":1.,"preview_rgb":fallback}),
    )
}

pub(super) fn rgb(v: &Value) -> Option<[u8; 3]> {
    let hex = preview(v).ok()?;
    let s = hex.strip_prefix('#')?;
    if !s.is_ascii() || s.len() != 6 {
        return None;
    }
    Some([
        u8::from_str_radix(&s[..2], 16).ok()?,
        u8::from_str_radix(&s[2..4], 16).ok()?,
        u8::from_str_radix(&s[4..], 16).ok()?,
    ])
}
pub(super) fn dashes(raw: &str) -> Vec<f64> {
    raw.split_whitespace()
        .filter_map(|s| gsl_syntax::length_mm(s).ok())
        .collect()
}
pub(super) fn svg_paint(raw: &str, key: &str, extra: &mut String) -> String {
    if let Some(v) = color(raw) {
        if let Ok(hex) = preview(&v) {
            if let Ok(op) = alpha(&v) {
                if op < 1. {
                    let _ = write!(extra, " {key}-opacity=\"{op:.4}\"");
                }
            }
            return hex;
        }
    }
    raw.to_string()
}
