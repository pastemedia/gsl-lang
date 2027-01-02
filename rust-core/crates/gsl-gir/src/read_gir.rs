//! Import typed GIR directly. Do not evaluate source strings in extension fields.
use gsl_syntax::{DocumentAst, LayerAst, NodeAst, PageAst, Prop};
use serde_json::Value;

fn id(v: &Value) -> Result<String, String> {
    v["id"]
        .as_str()
        .filter(|s| !s.is_empty())
        .map(str::to_owned)
        .ok_or_else(|| "Missing GIR ID".into())
}
fn field(k: &str, v: impl ToString) -> Prop {
    Prop {
        key: k.into(),
        value: v.to_string(),
    }
}
fn dimension(g: &Value, key: &str) -> Result<f64, String> {
    g[key]
        .as_f64()
        .ok_or_else(|| format!("Missing or invalid {key}"))
}
fn geometry(g: &Value) -> Result<Prop, String> {
    let (w, h) = (dimension(g, "w_mm")?, dimension(g, "h_mm")?);
    if w < 0. || h < 0. {
        return Err("Negative frame size".into());
    }
    Ok(field("size", format!("{w}mm {h}mm")))
}
pub(super) fn paint(v: &Value) -> Result<String, String> {
    if v["space"] == "none" {
        return Ok("none".into());
    }
    let rgb = if v["space"] == "rgb" {
        &v["channels"]
    } else {
        &v["preview_rgb"]
    };
    if let Some(c) = rgb.as_array().filter(|c| c.len() == 3) {
        let mut color = String::from("#");
        for channel in c {
            let byte = channel.as_f64().ok_or("Invalid RGB channel")?.round() as u8;
            color.push_str(&format!("{byte:02x}"));
        }
        return Ok(color);
    }
    if v["space"] == "cmyk" {
        let values = v["channels"]
            .as_array()
            .filter(|v| v.len() == 4)
            .ok_or("Invalid CMYK")?;
        let channels = values
            .iter()
            .map(|x| x.as_f64().map(|n| format!("{n}%")).ok_or("Invalid channel"))
            .collect::<Result<Vec<_>, _>>()?;
        return Ok(format!("cmyk({})", channels.join(",")));
    }
    Err("Unsupported GIR colour".into())
}
fn styles(v: &Value) -> Vec<Prop> {
    vec![
        field("opacity", v["opacity"].as_f64().unwrap_or(1.)),
        field("blend", v["blend"].as_str().unwrap_or("normal")),
    ]
}
fn children(v: &Value) -> Result<Vec<NodeAst>, String> {
    let Some(items) = v.as_array() else {
        if v.is_null() {
            return Ok(vec![]);
        }
        return Err("Invalid GIR nodes".into());
    };
    items
        .iter()
        .filter(|v| v["visible"] != false)
        .map(node)
        .collect()
}
fn node(v: &Value) -> Result<NodeAst, String> {
    let kind = v["kind"].as_str().ok_or("Missing node kind")?;
    if !matches!(
        kind,
        "group"
            | "text"
            | "rect"
            | "ellipse"
            | "circle"
            | "path"
            | "line"
            | "qrcode"
            | "barcode"
            | "image"
    ) {
        return Err(format!("Unsupported GIR node or effect on {}", id(v)?));
    }
    let g = &v["geometry"];
    let mut props = styles(v);
    if let Some(clip) = v["clip_d"].as_str() {
        props.push(field("@clip", clip));
    }
    if matches!(kind, "qrcode" | "barcode") {
        let expected = if kind == "qrcode" { "qr" } else { "code128" };
        if v["code"]["type"] != expected {
            return Err(format!("Expected {expected} on {}", id(v)?));
        }
        props.push(field(
            "@payload",
            v["code"]["value"].as_str().ok_or("Missing code data")?,
        ));
    }
    if kind == "image" {
        let image = &v["image"];
        props.push(field(
            "@image",
            image["src"]
                .as_str()
                .ok_or_else(|| format!("Missing image source on {}", v["id"]))?,
        ));
        props.push(field("fit", image["fit"].as_str().unwrap_or("contain")));
        props.push(field(
            "crop-anchor",
            image["crop_anchor"].as_str().unwrap_or("center"),
        ));
        let adj = &image["adjustments"];
        for key in ["brightness", "contrast", "grayscale"] {
            if let Some(value) = adj.get(key) {
                props.push(field(key, value));
            }
        }
        for (key, prop) in [("blur_mm", "blur"), ("clip_radius_mm", "clip-radius")] {
            if let Some(value) = adj.get(key) {
                props.push(field(prop, format!("{value}mm")));
            }
        }
    }
    props.push(geometry(g)?);
    props.push(field(
        "at",
        format!("{}mm {}mm", dimension(g, "x_mm")?, dimension(g, "y_mm")?),
    ));
    for key in ["fill", "stroke"] {
        let col = &v[key];
        if !col.is_null() {
            let hex = super::effects::preview(col)?;
            let opacity = col["alpha"].as_f64().unwrap_or(1.);
            if opacity < 1. && hex != "none" {
                let [r, g, b] = super::effects::rgb(col).ok_or("Invalid paint")?;
                props.push(field(key, format!("rgba({r},{g},{b},{opacity})")));
            } else {
                props.push(field(key, hex));
            }
        }
    }
    // Reserved internal properties retain typed offsets and colour data.
    for (key, tag) in [("fill_gradient", "@gradient"), ("shadow", "@shadow")] {
        if !v[key].is_null() {
            props.push(field(tag, &v[key]));
        }
    }
    for key in ["stroke_linecap", "stroke_linejoin"] {
        if let Some(s) = v[key].as_str() {
            props.push(field(&key.replace('_', "-"), s));
        }
    }
    if let Some(dash) = v["stroke_dasharray"].as_array().filter(|a| !a.is_empty()) {
        let values = dash
            .iter()
            .map(|d| {
                d.as_f64()
                    .map(|x| format!("{x}mm"))
                    .ok_or("Invalid dash length")
            })
            .collect::<Result<Vec<_>, _>>()?;
        props.push(field("stroke-dasharray", values.join(" ")));
    }
    for (src, dest) in [
        ("stroke_width_mm", "stroke-width"),
        ("radius_mm", "radius"),
        ("rotate_deg", "rotate"),
    ] {
        if let Some(n) = v[src].as_f64() {
            props.push(field(dest, n));
        }
    }
    if let Some(path) = v["d"].as_str() {
        props.push(field("d", path));
    }
    if let Some(pair) = v["to_mm"].as_array().filter(|p| p.len() == 2) {
        props.push(field(
            "to",
            format!(
                "{}mm {}mm",
                pair[0].as_f64().ok_or("Invalid line")?,
                pair[1].as_f64().ok_or("Invalid line")?
            ),
        ));
    }
    if kind == "text" {
        let t = &v["text"];
        if v["discretionary_hyphen"] == true {
            props.push(field("@discretionary-hyphen", "true"));
        }
        if let Some(context) = v.get("shape_context") {
            let content = t["content"].as_str().ok_or("Missing text content")?;
            let word = context["text"]
                .as_str()
                .filter(|s| s.len() <= 8192 && !content.is_empty() && s.contains(content))
                .ok_or("Invalid shape context")?;
            let offset = dimension(context, "offset_mm")?;
            let width = dimension(context, "width_mm")?;
            if offset < 0. || offset > width {
                return Err("Invalid context geometry".into());
            }
            props.push(field("@shape-text", word));
            props.push(field("@shape-offset", offset));
            props.push(field("@shape-width", width));
        }
        if let Some(lines) = t["wrapped_lines"].as_array() {
            let text = lines.iter().filter_map(Value::as_str).collect::<Vec<_>>();
            if !text.is_empty() {
                props.push(field("@lines", text.join("\n")));
            }
        }
        props.push(field(
            "content",
            format!(
                "\"{}\"",
                t["content"].as_str().ok_or("Missing text content")?
            ),
        ));
        if let Some(value) = t["font_variations"].as_str().filter(|s| !s.is_empty()) {
            props.push(field("font-variations", format!("\"{value}\"")));
        }
        for key in [
            "font_optical_sizing",
            "font_family",
            "direction",
            "font_features",
            "text_align",
            "text_decoration",
            "overflow",
        ] {
            if let Some(s) = t[key].as_str() {
                props.push(field(&key.replace('_', "-"), s));
            }
        }
        for (key, unit) in [
            ("font_size_pt", "pt"),
            ("font_weight", ""),
            ("line_height", ""),
            ("letter_spacing_pt", "pt"),
        ] {
            if let Some(n) = t[key].as_f64() {
                props.push(field(
                    &key.trim_end_matches("_pt").replace('_', "-"),
                    format!("{n}{unit}"),
                ));
            }
        }
    }
    Ok(NodeAst {
        kind: kind.into(),
        id: id(v)?,
        props,
        children: children(&v["children"])?,
    })
}

pub fn gir_to_svg_page(raw: &str, selector: Option<&str>) -> Result<String, String> {
    gir_to_svg_at(raw, selector, None)
}

pub fn gir_to_svg_at(
    raw: &str,
    selector: Option<&str>,
    base: Option<&std::path::Path>,
) -> Result<String, String> {
    let root: Value = serde_json::from_str(raw).map_err(|e| e.to_string())?;
    let doc = document_from_gir(&root)?;
    super::document_to_svg_at(&doc, selector, base)
}

pub fn document_from_gir(root: &Value) -> Result<DocumentAst, String> {
    if root["gir_version"] != "0.2" {
        return Err("Expected GIR version 0.2".into());
    }
    validate(root)?;
    let d = &root["document"];
    let mut pages = vec![];
    for p in d["pages"].as_array().ok_or("Missing pages")? {
        let mut layers = vec![];
        for l in p["layers"].as_array().ok_or("Missing layers")? {
            if l["visible"] == false {
                continue;
            }
            layers.push(LayerAst {
                id: id(l)?,
                implicit: false,
                is_plate: false,
                props: styles(l),
                nodes: children(&l["nodes"])?,
            });
        }
        pages.push(PageAst {
            id: id(p)?,
            props: vec![geometry(&p["trim_box"])?],
            layers,
        });
    }
    let doc = DocumentAst {
        id: id(d)?,
        gsl_version: root["gsl_version"]
            .as_str()
            .ok_or("Missing GSL version")?
            .into(),
        pages,
        outputs: vec![],
        plates: vec![],
        props: vec![],
    };
    Ok(doc)
}

pub(super) fn validate(root: &Value) -> Result<(), String> {
    static SCHEMA: std::sync::OnceLock<jsonschema::Validator> = std::sync::OnceLock::new();
    let schema = SCHEMA.get_or_init(|| {
        let value: Value =
            serde_json::from_str(include_str!("../../../../gsl/resources/gir.schema.json"))
                .expect("bundled GIR schema");
        jsonschema::validator_for(&value).expect("valid GIR schema")
    });
    schema
        .validate(root)
        .map_err(|e| format!("Invalid GIR at {}: {e}", e.instance_path))
}
