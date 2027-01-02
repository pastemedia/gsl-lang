//! Typed GIR 0.2 fields for Python consumers, retaining the original native props.
use super::{parse_mm_pair, parse_one_mm, parse_scalar_prop, parse_two_mm, prop_val, shaping};
use gsl_syntax::{DocumentAst, NodeAst, Prop};
use serde_json::{json, Map, Value};

fn prop<'a>(fields: &'a [Prop], name: &str) -> Option<&'a str> {
    fields
        .iter()
        .rev()
        .find(|p| p.key == name)
        .map(|p| p.value.as_str())
}
fn number(raw: Option<&str>, fallback: f64) -> f64 {
    raw.and_then(|s| {
        s.trim_end_matches("ppi")
            .trim_end_matches('%')
            .parse::<f64>()
            .ok()
    })
    .filter(|x| x.is_finite())
    .unwrap_or(fallback)
}
fn scalar(x: f64) -> Value {
    if x.fract() == 0. && x.abs() < i64::MAX as f64 {
        json!(x as i64)
    } else {
        json!(x)
    }
}
fn frame(x: f64, y: f64, w: f64, h: f64) -> Value {
    json!({"x_mm":x,"y_mm":y,"w_mm":w,"h_mm":h})
}
pub(super) fn asset(raw: Option<&str>) -> Option<&str> {
    raw?.strip_prefix("asset")?
        .trim()
        .strip_prefix('(')?
        .strip_suffix(')')?
        .trim()
        .strip_prefix('"')?
        .strip_suffix('"')
}
pub(super) fn color(raw: &str) -> Option<Value> {
    let s = raw.trim();
    if s == "none" {
        return Some(json!({"space":"none","channels":[]}));
    }
    if let Some((name, vals)) = s.split_once('(') {
        let name = name.trim();
        if name == "spot" {
            let args = super::effects::arguments(vals.strip_suffix(')')?)?;
            let ink = args.first()?.strip_prefix('"')?.strip_suffix('"')?;
            let tint = match args.get(1) {
                Some(value) if args.len() > 2 || value.ends_with('%') => {
                    value.trim_end_matches('%').parse::<f64>().ok()?
                }
                Some(value) => value.parse().unwrap_or(100.),
                None => 100.,
            };
            let mut channels = json!([tint]);
            let fallback = match args
                .last()
                .filter(|v| args.len() > 1 && !v.ends_with('%') && v.parse::<f64>().is_err())
            {
                Some(v) => {
                    let alternate = color(v)?;
                    if alternate["space"] == "cmyk" {
                        channels = alternate["channels"].clone();
                    }
                    super::effects::rgb(&alternate)?
                }
                None => [128, 128, 128],
            };
            return Some(
                json!({"space":"spot","ink_name":ink,"tint":tint/100.,"channels":channels,"fallback_rgb":fallback,"preview_rgb":fallback.map(|c| (255. - (255. - c as f64)*tint/100.).round_ties_even() as u8)}),
            );
        }
        let mut v = vals
            .strip_suffix(')')?
            .split(|c: char| c == ',' || c.is_whitespace())
            .filter(|v| !v.is_empty())
            .map(|v| v.trim_end_matches('%').parse::<f64>().ok())
            .collect::<Option<Vec<_>>>()?;
        if matches!((name, v.len()), ("rgb", 3) | ("cmyk", 4) | ("lab", 3)) {
            return Some(json!({"space":name,"channels":v}));
        }
        if name == "rgba" && v.len() == 4 {
            let a = v.pop()?;
            return Some(json!({"space":"rgb","channels":v,"alpha":a}));
        }
        return None;
    }
    if let Some(c) = super::effects::named(s) {
        return Some(c);
    }
    let hex = s.strip_prefix('#')?;
    if !hex.is_ascii() || !matches!(hex.len(), 3 | 4 | 6 | 8) {
        return None;
    }
    let step = if hex.len() <= 4 { 1 } else { 2 };
    let alpha = if hex.len() == 4 * step {
        u8::from_str_radix(&hex[3 * step..], 16).ok()? as f64 / if step == 1 { 15. } else { 255. }
    } else {
        1.
    };
    let channels = (0..3)
        .map(|i| {
            u8::from_str_radix(&hex[i * step..(i + 1) * step], 16)
                .ok()
                .map(|v| if step == 1 { v * 17 } else { v })
        })
        .collect::<Option<Vec<_>>>()?;
    Some(json!({"space":"rgb","channels":channels,"alpha":alpha}))
}
fn node(n: &NodeAst, plates: &Map<String, Value>) -> Value {
    let get = |key: &str| prop_val(n, key);
    let (x, y) = parse_two_mm(get("at"), (0., 0.));
    let (w, h) = parse_two_mm(get("size"), (0., 0.));
    let (tx, ty) = parse_two_mm(get("to"), (0., 0.));
    let props = n
        .props
        .iter()
        .filter(|p| !p.key.starts_with('@'))
        .map(|p| (p.key.clone(), json!(p.value)))
        .collect::<Map<_, _>>();
    let rotate = get("rotate").unwrap_or("0");
    let angle = if let Some(v) = rotate.strip_suffix("rad") {
        number(Some(v), 0.).to_degrees()
    } else {
        number(Some(rotate.trim_end_matches("deg")), 0.)
    };
    let mut result = json!({"id":n.id,"kind":n.kind,"props":props,"geometry":frame(x,y,w,h),
        "children":n.children.iter().map(|child|node(child,plates)).collect::<Vec<_>>(),"visible":get("visible")!=Some("false"),
        "opacity":number(get("opacity"),1.) / if get("opacity").is_some_and(|v|v.ends_with('%')){100.}else{1.},
        "rotate_deg":angle,"blend":get("blend").unwrap_or("normal"),"radius_mm":parse_one_mm(get("radius"),0.),
        "stroke_width_mm":parse_one_mm(get("stroke-width"),0.25),"to_mm":[tx,ty],
        "d":get("d").unwrap_or("").trim_matches('"'),"overprint":get("overprint")==Some("true")});
    if let Some(rank) = get("reading-order").and_then(|s| s.parse::<u32>().ok()) {
        result["reading_order"] = json!(rank);
    }
    if let Some(language) = get("language") {
        result["language"] = json!(gsl_syntax::string_content(language));
    }
    if let Some(alt) = get("alt") {
        result["alt"] = json!(gsl_syntax::string_content(alt));
    }
    if let Some(text) = get("@shape-text") {
        result["shape_context"] = json!({"text":text,"offset_mm":number(get("@shape-offset"),0.),"width_mm":number(get("@shape-width"),0.)});
    }
    if get("@discretionary-hyphen") == Some("true") {
        result["discretionary_hyphen"] = json!(true);
    }
    for (prop, key) in [
        ("@writing-mode", "writing_mode"),
        ("@ruby-id", "ruby_id"),
        ("@ruby-role", "ruby_role"),
    ] {
        if let Some(value) = get(prop) {
            result[key] = json!(value);
        }
    }
    if let Some(direction) = get("@inline") {
        result["inline_direction"] = json!(direction);
    }
    if let Some(direction) = get("@paragraph-direction") {
        result["paragraph_direction"] = json!(direction);
    }
    if let Some(text) = get("@reading") {
        result["reading_text"] = json!(text);
    }
    if let Some(cell) = get("@cell") {
        result["cell"] = json!(cell
            .split_whitespace()
            .filter_map(|v| v.parse::<usize>().ok())
            .collect::<Vec<_>>());
    }
    if let Some(clip) = get("@clip") {
        result["clip_d"] = json!(clip);
    }
    if let Some(id) = get("plate") {
        result["plate"] = json!(id);
        if plates[id]["overprint"] == true {
            result["overprint"] = json!(true);
        }
    }
    for key in ["fill", "stroke"] {
        if let Some(value) = get(key).and_then(color) {
            result[key] = value;
        }
    }
    if let Some(grad) = super::effects::gradient(n) {
        result["fill"] = grad["stops"][0]["color"].clone();
        result["fill_gradient"] = grad;
    } else if get("fill").is_none()
        && matches!(
            n.kind.as_str(),
            "rect" | "circle" | "ellipse" | "path" | "text" | "barcode" | "qrcode"
        )
    {
        result["fill"] = color("black").unwrap();
    }
    if let Some(shadow) = super::effects::shadow(n) {
        result["shadow"] = shadow;
    }
    if let Some(dash) = get("stroke-dasharray") {
        result["stroke_dasharray"] = json!(super::effects::dashes(dash));
    }
    result["stroke_linecap"] = json!(get("stroke-linecap").unwrap_or("butt"));
    result["stroke_linejoin"] = json!(get("stroke-linejoin").unwrap_or("miter"));
    match n.kind.as_str() {
        "text" => {
            result["text"] = json!({"content":shaping::content(n),"text_transform":get("text-transform").unwrap_or("none"),
              "missing_glyphs":get("@missing-glyphs").and_then(|v|v.parse::<usize>().ok()).unwrap_or(0),
              "wrapped_lines":get("@lines").map(|s|s.split('\n').collect::<Vec<_>>()).unwrap_or_default(),
              "font_family":shaping::families(n),"font_weight":shaping::weight(n),
              "font_size_pt":parse_one_mm(get("font-size"),12.*25.4/72.)*72./25.4,
              "letter_spacing_pt":parse_one_mm(get("letter-spacing"),0.)*72./25.4,
              "direction":get("direction").unwrap_or("auto"),"font_features":get("font-features").unwrap_or("").trim_matches('"'),
              "line_height":number(get("line-height"),1.25),"overflow":get("overflow").unwrap_or("visible"),
              "text_align":get("text-align").unwrap_or("left"),"text_decoration":get("text-decoration").unwrap_or("none")});
            for (key, field) in [
                ("font-variations", "font_variations"),
                ("font-optical-sizing", "font_optical_sizing"),
            ] {
                if let Some(value) = get(key) {
                    result["text"][field] = json!(value.trim_matches('"'));
                }
            }
            for (key, field) in [("@bookmark", "bookmark_level"), ("@link-page", "link_page")] {
                if let Some(value) = get(key).and_then(|v| v.parse::<usize>().ok()) {
                    result["text"][field] = json!(value);
                }
            }
            if let Some(description) = get("link-description") {
                result["text"]["link_description"] =
                    json!(gsl_syntax::string_content(description).trim());
            }
            if let Some(uri) = get("@uri") {
                result["text"]["href"] = json!(uri);
            }
            if let Some(targets) = get("@link-pages") {
                result["text"]["line_links"] = json!(targets
                    .split_whitespace()
                    .filter_map(|v| v.parse::<usize>().ok())
                    .collect::<Vec<_>>());
            }
        }
        "image" => {
            let factor = |key| match get(key) {
                Some(raw) if raw.ends_with('%') => number(Some(raw), 100.) / 100.,
                raw => number(raw, 1.),
            };
            result["image"] = json!({
                "src": asset(get("src")),
                "fit": get("fit").unwrap_or("contain"),
                "crop_anchor": get("crop-anchor").unwrap_or("center"),
                "adjustments": {
                    "brightness": factor("brightness"),
                    "contrast": factor("contrast"),
                    "grayscale": get("grayscale") == Some("true"),
                    "blur_mm": parse_one_mm(get("blur"), 0.),
                    "clip_radius_mm": parse_one_mm(get("clip-radius"), 0.)
                }
            });
        }
        "qrcode" | "barcode" => {
            result["code"] = json!({"value":super::codes::payload(n),"type":if n.kind=="qrcode"{"qr"}else{"code128"}})
        }
        _ => (),
    }
    result
}

pub(super) fn encode(doc: &DocumentAst, hash: &str, base_dir: &str) -> String {
    let size = parse_mm_pair(doc, "size", (210., 297.));
    let bleed = parse_scalar_prop(doc, "bleed", "mm", 0.);
    let safe = parse_scalar_prop(doc, "safe-inset", "mm", 0.);
    let mut plates = Map::new();
    for plate in &doc.plates {
        let get = |key: &str| prop_val(plate, key);
        plates.insert(
            plate.id.clone(),
            json!({"id":plate.id,
          "ink_name":get("ink-name").unwrap_or(&plate.id).trim_matches('"'),
          "plate_type":get("type").unwrap_or("spot"),
          "overprint":get("overprint")!=Some("false"),
          "choke_mm":parse_one_mm(get("choke"),0.)}),
        );
    }
    let mut pages = vec![];
    for page in &doc.pages {
        let (w, h) = parse_two_mm(prop(&page.props, "size"), size);
        let b = parse_one_mm(prop(&page.props, "bleed"), bleed);
        let s = parse_one_mm(prop(&page.props, "safe-inset"), safe);
        let layers=page.layers.iter().map(|l|json!({"id":l.id,"is_plate":l.is_plate,
          "opacity":number(prop(&l.props,"opacity"),1.) / if prop(&l.props,"opacity").is_some_and(|v| v.ends_with('%')) {100.} else {1.},"visible":prop(&l.props,"visible")!=Some("false"),
          "blend":prop(&l.props,"blend").unwrap_or("normal"),"nodes":l.nodes.iter().map(|child|node(child,&plates)).collect::<Vec<_>>() })).collect::<Vec<_>>();
        pages.push(
            json!({"id":page.id,"layers":layers,"bleed_mm":b,"safe_inset_mm":s,
          "trim_box":frame(0.,0.,w,h),"bleed_box":frame(-b,-b,w+2.*b,h+2.*b),
          "safe_box":frame(s,s,(w-2.*s).max(0.),(h-2.*s).max(0.))}),
        );
    }
    let mut outputs = Map::new();
    for o in &doc.outputs {
        let get = |key: &str| prop_val(o, key);
        let policy = if get("missing-font") == Some("error") {
            "embed-required"
        } else {
            get("font-policy").unwrap_or("allow-fallback")
        };
        outputs.insert(o.id.clone(),json!({"id":o.id,"format":get("format").unwrap_or("pdf"),
            "font_policy":policy,"conformance":get("conformance").map(|s|s.replace(' ',"").trim_matches('"').to_string()),
            "output_intent":asset(get("output-intent")),"minimum_effective_ppi":number(get("minimum-effective-ppi"),250.),
            "crop_marks":get("crop-marks")==Some("true"),"missing_profile":get("missing-profile").unwrap_or("error"),
            "unsupported_effect":get("unsupported-effect").unwrap_or("warn"),
            "max_total_ink_coverage":get("maximum-ink-coverage").map(|s|number(Some(s),300.))}));
    }
    json!({"gir_version":"0.2","gsl_version":doc.gsl_version,"source_hash":hash,"base_dir":base_dir,"producer":"gsl-rust",
       "palettes":{},"plates":plates,"document":{"id":doc.id,"size_mm":[scalar(size.0),scalar(size.1)],
       "bleed_mm":scalar(bleed),"safe_inset_mm":scalar(safe),"preview_ppi":parse_scalar_prop(doc,"preview-ppi","ppi",144.),
       "working_profile":asset(prop(&doc.props,"working-profile")),"pages":pages,"outputs":outputs}}).to_string()
}
