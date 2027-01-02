//! Native GSL GIR compiler and SVG renderer.
mod shaping;

use gsl_syntax::{parse_document, DocumentAst, NodeAst};

mod interchange;
mod effects;
mod codes;
mod images;
pub mod preflight;
pub mod inks;
pub mod icc;
mod read_gir;
pub use read_gir::{document_from_gir, gir_to_svg_at, gir_to_svg_page};

fn parse_mm_pair(doc: &DocumentAst, key: &str, default_val: (f64, f64)) -> (f64, f64) {
    let value = doc.props.iter().find(|p| p.key == key).map(|p| p.value.as_str());
    parse_two_mm(value, default_val)
}

fn parse_scalar_prop(doc: &DocumentAst, key: &str, suffix: &str, default_val: f64) -> f64 {
    if suffix == "mm" {
        let value = doc.props.iter().find(|p| p.key == key).map(|p| p.value.as_str());
        return parse_one_mm(value, default_val);
    }
    doc.props
        .iter()
        .find(|p| p.key == key)
        .and_then(|p| p.value.trim().trim_end_matches(suffix).parse::<f64>().ok())
        .unwrap_or(default_val)
}

pub fn document_to_gir_json(doc: &DocumentAst) -> String {
    interchange::encode(doc, "", ".")
}

pub fn compile_to_gir_json(src: &str) -> Result<String, String> {
    compile_to_gir_at(src, ".")
}

fn validate_node(n: &NodeAst) -> Result<(), String> {
    effects::validate(n)?;
    if matches!(n.kind.as_str(), "qrcode" | "barcode") {
        codes::validate(n)?;
    }
    n.children.iter().try_for_each(validate_node)
}

pub fn compile_to_gir_at(src: &str, base_dir: &str) -> Result<String, String> {
    compile_with_options(src, base_dir, None, 0.)
}

pub fn compile_with_options(src: &str, base_dir: &str, variant: Option<&str>, seconds: f64) -> Result<String, String> {
    let ast = gsl_syntax::parse_document_with_options(src, variant, seconds)?;
    validated_gir(&ast, src, base_dir)
}

/// Encode the same resolved document used for a live SVG preview.
pub fn validated_gir(ast: &DocumentAst, src: &str, base_dir: &str) -> Result<String, String> {
    use sha2::{Digest, Sha256};
    for (props, key) in std::iter::once((&ast.props, "working-profile"))
        .chain(ast.outputs.iter().map(|o| (&o.props, "output-intent")))
    {
        for prop in props.iter().filter(|p| p.key == key) {
            if interchange::asset(Some(&prop.value)).is_none() {
                return Err(format!("{key} requires an ICC asset"));
            }
        }
    }
    for page in &ast.pages {
        for layer in &page.layers {
            layer.nodes.iter().try_for_each(validate_node)?;
        }
    }
    let json = interchange::encode(ast, &format!("{:x}", Sha256::digest(src.as_bytes())), base_dir);
    read_gir::validate(&serde_json::from_str(&json).map_err(|e| e.to_string())?)?;
    Ok(json)
}

fn xml_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            c => out.push(c),
        }
    }
    out
}

fn prop_val<'a>(n: &'a NodeAst, key: &str) -> Option<&'a str> {
    n.props.iter().find(|p| p.key == key).map(|p| p.value.as_str())
}

fn svg_length(value: &str) -> Option<f64> {
    // Keep legacy unitless coordinates in the SVG adapter.
    gsl_syntax::length_mm(value).ok().or_else(|| value.parse::<f64>().ok().filter(|v| v.is_finite()))
}

fn parse_two_mm(raw: Option<&str>, def: (f64, f64)) -> (f64, f64) {
    raw.and_then(|s| {
        let mut values = s.split_whitespace();
        Some((svg_length(values.next()?)?, svg_length(values.next()?)?))
    }).unwrap_or(def)
}

fn parse_one_mm(raw: Option<&str>, def: f64) -> f64 {
    raw.and_then(|s| svg_length(s.trim())).unwrap_or(def)
}

fn cmyk_preview(raw: &str) -> Option<String> {
    let channels = raw.strip_prefix("cmyk")?.trim().strip_prefix('(')?.strip_suffix(')')?;
    let values: Vec<_> = channels.split(|c: char| c == ',' || c.is_whitespace())
        .filter(|v| !v.is_empty())
        .map(|v| v.trim_end_matches('%').parse::<f64>().ok())
        .collect::<Option<_>>()?;
    let [c, m, y, k] = values[..] else { return None };
    let channel = |ink: f64| (255.0 * (1.0 - ink / 100.0) * (1.0 - k / 100.0)).round_ties_even() as u8;
    Some(format!("#{:02x}{:02x}{:02x}", channel(c), channel(m), channel(y)))
}

fn resolve_svg_col(raw: &str) -> &str {
    let t = raw.trim();
    if t.starts_with("cmyk") || t.starts_with("spot") || t.contains('.') {
        "#1e293b"
    } else {
        t
    }
}

fn node_to_svg(n: &NodeAst, out: &mut String, indent: &str, fonts: &mut Option<cosmic_text::FontSystem>, base: Option<&std::path::Path>) -> Result<(), String> {
    let (x, y) = parse_two_mm(prop_val(n, "at"), (0.0, 0.0));
    let (w, h) = parse_two_mm(prop_val(n, "size"), (0.0, 0.0));
    if prop_val(n, "visible") == Some("false") { return Ok(()); }
    let raw_fill = prop_val(n, "fill").unwrap_or(if n.kind=="group" {"none"}else{"black"});
    let mut extra = String::new();
    let fill_value = if prop_val(n,"@gradient").is_some() || raw_fill.starts_with("linear-gradient") || raw_fill.starts_with("radial-gradient") {
        format!("url(#grad_{})", n.id)
    } else {
        effects::svg_paint(raw_fill,"fill",&mut extra)
    };
    let fill=fill_value.as_str();
    if prop_val(n,"shadow").is_some() || prop_val(n,"@shadow").is_some(){
        extra.push_str(&format!(" filter=\"url(#shd_{})\"", xml_escape(&n.id)));
    }
    if n.kind!="table" {
        if let Some(st)=prop_val(n,"stroke").or_else(||(n.kind=="line").then_some("black")).filter(|s|*s!="none"){
            let ink=effects::svg_paint(st,"stroke",&mut extra);
            let width=parse_one_mm(prop_val(n,"stroke-width"),0.25);
            extra.push_str(&format!(" stroke=\"{}\" stroke-width=\"{width}\"",xml_escape(&ink)));
            if let Some(dash)=prop_val(n,"stroke-dasharray"){
                let values=effects::dashes(dash).iter().map(f64::to_string).collect::<Vec<_>>().join(" ");
                extra.push_str(&format!(" stroke-dasharray=\"{values}\""));
            }
            for attr in ["stroke-linecap","stroke-linejoin"]{
                if let Some(value)=prop_val(n,attr){extra.push_str(&format!(" {attr}=\"{}\"",xml_escape(value)));}
            }
        }
    }
    if let Some(op_raw) = prop_val(n, "opacity") {
        if let Ok(raw) = op_raw.trim_end_matches('%').parse::<f64>() {
            let op = if op_raw.ends_with('%') {raw / 100.} else {raw};
            if op < 1.0 {
                extra.push_str(&format!(" opacity=\"{:.3}\"", op));
            }
        }
    }
    if let Some(bm_raw) = prop_val(n, "blend") {
        let bm = bm_raw.trim();
        if !bm.is_empty() && bm != "normal" {
            extra.push_str(&format!(" style=\"mix-blend-mode:{}\"", xml_escape(bm)));
        }
    }
    let mut group_transform = format!("translate({x},{y})");
    if let Some(rot_raw) = prop_val(n, "rotate") {
        let rt = rot_raw.trim();
        let deg_opt = if let Some(v) = rt.strip_suffix("rad") {
            v.trim().parse::<f64>().ok().map(|r| r.to_degrees())
        } else {
            rt.trim_end_matches("deg").trim().parse::<f64>().ok()
        };
        if let Some(deg) = deg_opt {
            if deg.abs() > 1e-4 {
                let (cx, cy) = match n.kind.as_str() {
                    "circle" | "path" | "line" | "group" => (x, y),
                    _ => (x + w / 2.0, y + h / 2.0),
                };
                if matches!(n.kind.as_str(), "group" | "path") {
                    group_transform.push_str(&format!(" rotate({deg:.3})"));
                } else {
                    extra.push_str(&format!(" transform=\"rotate({:.3} {} {})\"", deg, cx, cy));
                }
            }
        }
    }
    let id = xml_escape(&n.id);
    match n.kind.as_str() {
        "image" => {
            let (href, fit) = images::embed(n, base, w, h)?;
            out.push_str(&format!(r#"{indent}<image id="{id}" x="{x}" y="{y}" width="{w}" height="{h}" preserveAspectRatio="{fit}" href="{href}"{extra}/>
"#));
        }
        "barcode" | "qrcode" => {
            let (d, sx, sy) = codes::path(n, w, h)?;
            let (tx, ty) = if n.kind == "qrcode" {
                (x + (w - h).max(0.) / 2., y + (h - w).max(0.) / 2.)
            } else { (x, y) };
            out.push_str(&format!(r#"{indent}<g id="{id}" fill="{}"{extra}><path stroke="none" transform="translate({tx} {ty}) scale({sx} {sy})" d="{d}"/></g>
"#, xml_escape(fill)));
        }
        "rect" => {
            let r = parse_one_mm(prop_val(n, "radius"), 0.0);
            let rx = if r > 0.0 { format!(" rx=\"{}\" ry=\"{}\"", r, r) } else { String::new() };
            out.push_str(&format!(
                "{}<rect id=\"{}\" x=\"{}\" y=\"{}\" width=\"{}\" height=\"{}\"{} fill=\"{}\"{} />\n",
                indent, id, x, y, w, h, rx, xml_escape(fill), extra
            ));
        }
        "circle" => {
            let r = parse_one_mm(prop_val(n, "radius"), 10.0);
            out.push_str(&format!(
                "{}<circle id=\"{}\" cx=\"{}\" cy=\"{}\" r=\"{}\" fill=\"{}\"{} />\n",
                indent, id, x, y, r, xml_escape(fill), extra
            ));
        }
        "ellipse" => {
            out.push_str(&format!(
                "{}<ellipse id=\"{}\" cx=\"{}\" cy=\"{}\" rx=\"{}\" ry=\"{}\" fill=\"{}\"{} />\n",
                indent, id, x + w / 2.0, y + h / 2.0, w / 2.0, h / 2.0, xml_escape(fill), extra
            ));
        }
        "line" => {
            let (x2, y2) = parse_two_mm(prop_val(n, "to"), (x, y));
            out.push_str(&format!("{indent}<line id=\"{id}\" x1=\"{x}\" y1=\"{y}\" x2=\"{x2}\" y2=\"{y2}\"{extra} />\n"));
        }
        "path" => {
            extra.push_str(&format!(r#" transform="{group_transform}""#));
            let d = prop_val(n, "d").unwrap_or("").trim_matches('"');
            out.push_str(&format!(
                "{}<path id=\"{}\" d=\"{}\" fill=\"{}\"{} />\n",
                indent, id, xml_escape(d), xml_escape(fill), extra
            ));
        }
        "polygon" => {
            let sides = prop_val(n, "sides")
                .and_then(|s| s.trim().parse::<usize>().ok())
                .unwrap_or(6)
                .max(3);
            let r = parse_one_mm(prop_val(n, "radius"), 15.0);
            let mut d_parts = Vec::with_capacity(sides + 1);
            for k in 0..sides {
                let ang = (-90.0 + (k as f64) * (360.0 / sides as f64)).to_radians();
                let px = x + ang.cos() * r;
                let py = y + ang.sin() * r;
                let cmd = if k == 0 { "M" } else { "L" };
                d_parts.push(format!("{} {:.3} {:.3}", cmd, px, py));
            }
            d_parts.push("Z".to_string());
            out.push_str(&format!(
                "{}<path id=\"{}\" d=\"{}\" fill=\"{}\"{} />\n",
                indent, id, d_parts.join(" "), xml_escape(fill), extra
            ));
        }
        "star" => {
            let sides = prop_val(n, "sides")
                .and_then(|s| s.trim().parse::<usize>().ok())
                .unwrap_or(5)
                .max(3);
            let outer_r = parse_one_mm(prop_val(n, "outer-radius"), parse_one_mm(prop_val(n, "radius"), 20.0));
            let inner_r = parse_one_mm(prop_val(n, "inner-radius"), outer_r * 0.45);
            let mut d_parts = Vec::with_capacity(sides * 2 + 1);
            for k in 0..(sides * 2) {
                let ang = (-90.0 + (k as f64) * (180.0 / sides as f64)).to_radians();
                let rr = if k % 2 == 0 { outer_r } else { inner_r };
                let px = x + ang.cos() * rr;
                let py = y + ang.sin() * rr;
                let cmd = if k == 0 { "M" } else { "L" };
                d_parts.push(format!("{} {:.3} {:.3}", cmd, px, py));
            }
            d_parts.push("Z".to_string());
            out.push_str(&format!(
                "{}<path id=\"{}\" d=\"{}\" fill=\"{}\"{} />\n",
                indent, id, d_parts.join(" "), xml_escape(fill), extra
            ));
        }
        "table" => {
            let rows_raw = prop_val(n, "rows").unwrap_or("").trim_matches('"');
            let rows: Vec<Vec<&str>> = rows_raw
                .split("\\n")
                .flat_map(|chunk| chunk.split('\n'))
                .map(|r| r.split('|').map(|c| c.trim()).collect::<Vec<&str>>())
                .filter(|r| !r.is_empty() && r.iter().any(|c| !c.is_empty()))
                .collect();
            if !rows.is_empty() && w > 0.0 && h > 0.0 {
                let n_rows = rows.len();
                let n_cols = rows.iter().map(|r| r.len()).max().unwrap_or(1).max(1);
                let row_h = h / n_rows as f64;
                let col_w = w / n_cols as f64;
                let pad = parse_one_mm(prop_val(n, "padding"), 2.0);
                let fs_pt = prop_val(n, "font-size")
                    .and_then(|s| s.trim().trim_end_matches("pt").trim_end_matches("mm").parse::<f64>().ok())
                    .unwrap_or(9.0);
                let fs_mm = fs_pt * (25.4 / 72.0);
                let hdr_fill = prop_val(n, "header-fill").map(resolve_svg_col).unwrap_or("#1e293b");
                let hdr_col = prop_val(n, "header-color").map(resolve_svg_col).unwrap_or("#ffffff");
                let stripe_fill = prop_val(n, "stripe-fill").map(resolve_svg_col).unwrap_or("#f1f5f9");
                let body_col = prop_val(n, "fill").map(resolve_svg_col).unwrap_or("#1e293b");
                let st_col = prop_val(n, "stroke").map(resolve_svg_col).unwrap_or("#cbd5e1");
                let sw = parse_one_mm(prop_val(n, "stroke-width"), 0.2);
                out.push_str(&format!("{}<g id=\"{}\"{}>\n", indent, id, extra));
                for (ri, row) in rows.iter().enumerate() {
                    let ry = y + ri as f64 * row_h;
                    let cell_fill = if ri == 0 {
                        hdr_fill
                    } else if ri % 2 == 0 {
                        stripe_fill
                    } else {
                        "#ffffff"
                    };
                    let txt_fill = if ri == 0 { hdr_col } else { body_col };
                    let fw = if ri == 0 { " font-weight=\"700\"" } else { "" };
                    for ci in 0..n_cols {
                        let cx = x + ci as f64 * col_w;
                        let cell_txt = row.get(ci).copied().unwrap_or("");
                        out.push_str(&format!(
                            "{}  <rect x=\"{:.3}\" y=\"{:.3}\" width=\"{:.3}\" height=\"{:.3}\" fill=\"{}\" stroke=\"{}\" stroke-width=\"{}\" />\n",
                            indent, cx, ry, col_w, row_h, xml_escape(cell_fill), xml_escape(st_col), sw
                        ));
                        out.push_str(&format!(
                            "{}  <text x=\"{:.3}\" y=\"{:.3}\" font-family=\"Noto Sans, sans-serif\" font-size=\"{:.3}\"{} fill=\"{}\">{}</text>\n",
                            indent,
                            cx + pad,
                            ry + (row_h + fs_mm * 0.7) / 2.0,
                            fs_mm,
                            fw,
                            xml_escape(txt_fill),
                            xml_escape(cell_txt)
                        ));
                    }
                }
                out.push_str(&format!("{}</g>\n", indent));
            }
        }
        "text" => {
            let fs_mm = prop_val(n, "font-size")
                .and_then(|s| gsl_syntax::length_mm(s).ok().or_else(|| s.parse::<f64>().ok().map(|pt| pt * 25.4 / 72.0)))
                .unwrap_or(12.0 * 25.4 / 72.0);
            if let Some(total)=prop_val(n,"@shape-width").and_then(|v|v.parse::<f64>().ok()) {
                let offset=prop_val(n,"@shape-offset").and_then(|v|v.parse::<f64>().ok()).unwrap_or(0.);
                let pad=h.max(fs_mm * 1.25).max(1.);
                let left=if offset<0.0001 {pad}else{0.};
                let right=if offset+w>=total-0.0001 {pad}else{0.};
                out.push_str(&format!(r#"<clipPath id="text_clip_{id}"><rect x="{}" y="{}" width="{}" height="{}"/></clipPath>"#,x-left,y-pad,w+left+right,3.*pad));
                extra.push_str(&format!(r#" clip-path="url(#text_clip_{id})""#));
            } else if prop_val(n,"overflow")==Some("clip") && w>0. && h>0. {
                out.push_str(&format!(r#"<clipPath id="text_clip_{id}"><rect x="{x}" y="{y}" width="{w}" height="{h}"/></clipPath>"#));
                extra.push_str(&format!(r#" clip-path="url(#text_clip_{id})""#));
            }
            let content = &shaping::content(n);
            let families = shaping::families(n);
            if let Some(path) = shaping::outline(fonts,n,content,fs_mm) {
                let direction = xml_escape(prop_val(n, "direction").unwrap_or("auto"));
                out.push_str(&format!(r#"{indent}<path id="{id}" aria-label="{}" font-family="{}" data-direction="{direction}" fill="{}" d="{path}"{extra}/>
"#,xml_escape(content),xml_escape(&families),xml_escape(fill)));
                return Ok(());
            }
            if let Some(decoration @ ("underline" | "line-through"))=prop_val(n,"text-decoration") {
                extra.push_str(&format!(r#" text-decoration="{decoration}""#));
            }
            let rtl = gsl_syntax::is_rtl(prop_val(n,"direction").unwrap_or("auto"),content);
            let axes = gsl_syntax::variations::Axes::parse(
                prop_val(n,"font-variations"), prop_val(n,"font-optical-sizing"),
                fs_mm, shaping::weight(n),
            )?;
            if !axes.is_empty() {
                extra.push_str(&format!(r#" style="font-variation-settings: {}""#,axes.css()));
            }
            if cfg!(target_arch = "wasm32") || prop_val(n,"@selectable").is_some() || rtl || !axes.is_empty() {
                let weight = shaping::weight(n);
                let step = prop_val(n, "line-height").and_then(|s| s.parse::<f64>().ok()).unwrap_or(1.25) * fs_mm;
                let x=x-prop_val(n,"@shape-offset").and_then(|s|s.parse::<f64>().ok()).unwrap_or(0.);
                let (tx, anchor) = match prop_val(n, "text-align") {
                    Some("center") => (x + w / 2., "middle"),
                    Some("right") => (x + w, if rtl { "start" } else { "end" }),
                    _ => (x, if rtl { "end" } else { "start" }),
                };
                if rtl { extra.push_str(r#" direction="rtl" unicode-bidi="isolate""#); }
                out.push_str(&format!(r#"{indent}<text id="{id}" text-anchor="{anchor}" font-family="{}" font-size="{fs_mm}" font-weight="{weight}" fill="{}"{extra}>"#, xml_escape(&families), xml_escape(fill)));
                for (i, line) in prop_val(n,"@shape-text").or_else(||prop_val(n, "@lines")).unwrap_or(content).split('\n').enumerate() {
                    let ty = y + fs_mm * 0.85 + i as f64 * step;
                    out.push_str(&format!(r#"<tspan x="{tx}" y="{ty}">{}</tspan>"#, xml_escape(line)));
                }
                out.push_str("</text>\n");
                return Ok(());
            }
            out.push_str(&format!(
                "{}<text id=\"{}\" x=\"{}\" y=\"{}\" font-family=\"{}, sans-serif\" font-size=\"{:.3}\" fill=\"{}\"{}>{}</text>\n",
                indent, id, x, y + fs_mm * 0.85, xml_escape(&families), fs_mm, xml_escape(fill), extra, xml_escape(content)
            ));
        }
        "group" => {
            if !n.children.is_empty() {
                if let Some(clip) = prop_val(n, "@clip") {
                    out.push_str(&format!(r#"<clipPath id="mask_{id}"><path d="{}"/></clipPath>"#, xml_escape(clip)));
                    extra.push_str(&format!(r#" clip-path="url(#mask_{id})""#));
                }
                out.push_str(&format!("{}<g id=\"{}\" transform=\"{}\"{}>\n", indent, id, group_transform, extra));
                for ch in &n.children {
                    node_to_svg(ch, out, &format!("{}  ", indent), fonts, base)?;
                }
                out.push_str(&format!("{}</g>\n", indent));
            }
        }
        _ => return Err(format!("Unsupported SVG node {} on {id}", n.kind)),
    }
    Ok(())
}

pub fn document_to_svg_page(doc: &DocumentAst, page_selector: Option<&str>) -> Result<String, String> {
    document_to_svg_at(doc, page_selector, None)
}

pub fn document_to_svg_at(doc: &DocumentAst, page_selector: Option<&str>, base: Option<&std::path::Path>) -> Result<String, String> {
    document_to_svg_frame(doc, page_selector, base).map(|(svg, _)| svg)
}

/// Return the selected page's SVG and physical size before SVG rasterization.
pub fn document_to_svg_frame(
    doc: &DocumentAst,
    page_selector: Option<&str>,
    base: Option<&std::path::Path>,
) -> Result<(String, [f64; 2]), String> {
    document_to_svg_with_bleed(doc, page_selector, base, 0.)
}

/// Expand the viewport before clipping so artwork beyond trim survives export.
pub fn document_to_svg_with_bleed(
    doc: &DocumentAst,
    page_selector: Option<&str>,
    base: Option<&std::path::Path>,
    bleed_mm: f64,
) -> Result<(String, [f64; 2]), String> {
    document_to_svg_with_fonts(doc, page_selector, base, bleed_mm, &mut None)
}

/// Keep font discovery and shaping caches local to one multipage print job.
pub fn document_to_svg_with_fonts(
    doc: &DocumentAst,
    page_selector: Option<&str>,
    base: Option<&std::path::Path>,
    bleed_mm: f64,
    fonts: &mut Option<cosmic_text::FontSystem>,
) -> Result<(String, [f64; 2]), String> {
    if !bleed_mm.is_finite() || bleed_mm < 0. { return Err("Invalid bleed".into()); }
    let (w_mm, h_mm) = parse_mm_pair(doc, "size", (210.0, 297.0));
    let page = match page_selector {
        None => doc.pages.first(),
        Some(sel) => {
            if let Ok(idx) = sel.parse::<usize>() {
                doc.pages.get(idx)
            } else {
                doc.pages.iter().find(|p| p.id == sel)
            }
        }
    };
    let Some(page) = page else {
        let sel = page_selector.unwrap_or("0");
        return Err(format!("Page '{}' not found in document '{}'", sel, doc.id));
    };
    let (w_mm, h_mm) = parse_two_mm(page.props.iter().find(|p| p.key == "size").map(|p| p.value.as_str()), (w_mm,h_mm));
    let (w_mm,h_mm) = (w_mm + 2. * bleed_mm, h_mm + 2. * bleed_mm);
    let origin = if bleed_mm == 0. { 0. } else { -bleed_mm };
    let mut defs: Vec<String> = Vec::new();
    for layer in &page.layers {
        for n in &layer.nodes {
            effects::collect(n, &mut defs)?;
        }
    }
    let mut out = format!(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n\
         <svg xmlns=\"http://www.w3.org/2000/svg\" width=\"{}mm\" height=\"{}mm\" viewBox=\"{origin} {origin} {} {}\" data-gsl-engine=\"rust-core\" data-page-id=\"{}\">\n",
        w_mm, h_mm, w_mm, h_mm, xml_escape(&page.id)
    );
    if !defs.is_empty() {
        out.push_str("  <defs>\n");
        for d in &defs {
            out.push_str(d);
        }
        out.push_str("  </defs>\n");
    }
    for layer in &page.layers {
        if layer.props.iter().any(|p| p.key == "visible" && p.value == "false") {
            continue;
        }
        let mut lattrs = String::new();
        if let Some(op_p) = layer.props.iter().find(|p| p.key == "opacity") {
            if let Ok(op) = op_p.value.trim().parse::<f64>() {
                if op < 1.0 {
                    lattrs.push_str(&format!(" opacity=\"{:.3}\"", op));
                }
            }
        }
        if let Some(bm_p) = layer.props.iter().find(|p| p.key == "blend") {
            let bm = bm_p.value.trim();
            if !bm.is_empty() && bm != "normal" {
                lattrs.push_str(&format!(" style=\"mix-blend-mode:{}\"", xml_escape(bm)));
            }
        }
        out.push_str(&format!("  <g id=\"layer-{}\"{}>\n", xml_escape(&layer.id), lattrs));
        for n in &layer.nodes {
            node_to_svg(n, &mut out, "    ", fonts, base)?;
        }
        out.push_str("  </g>\n");
    }
    out.push_str("</svg>\n");
    Ok((out, [w_mm, h_mm]))
}

pub fn document_to_svg(doc: &DocumentAst) -> String {
    document_to_svg_page(doc, None).unwrap_or_else(|_| {
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<svg xmlns=\"http://www.w3.org/2000/svg\" data-gsl-engine=\"rust-core\"></svg>\n".to_string()
    })
}

pub fn compile_to_svg_page(src: &str, page_selector: Option<&str>) -> Result<String, String> {
    let ast = parse_document(src)?;
    document_to_svg_page(&ast, page_selector)
}

pub fn compile_to_svg(src: &str) -> Result<String, String> {
    compile_to_svg_page(src, None)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preserves_source_version_and_rejects_invalid_versions() {
        let json = compile_to_gir_json("@version 0.7; document d {}").unwrap();
        assert!(json.contains(r#""gsl_version":"0.7""#));
        assert!(compile_to_gir_json("@version 99; document d {}").is_err());
        assert!(compile_to_gir_json("@version 0.1; @version 0.7; document d {}").is_err());
    }

    #[test]
    fn checks_ids_across_layers_and_versioned_page_scopes() {
        let pages = "document d { page a { rect r {} } page b { rect r {} } }";
        assert!(compile_to_gir_json(pages).is_ok());
        assert!(compile_to_gir_json(&format!("@version 0.7; {pages}")).is_err());
        let duplicate = "document d { page a { layer x { rect r {} } layer y { rect r {} } } }";
        assert!(compile_to_svg(duplicate).unwrap_err().contains("Duplicate node ID"));
    }

    #[test]
    fn compiles_canonical_poster_to_unified_gir_v02() {
        let src = r#"document poster { size: 210mm 297mm; bleed: 3mm; safe-inset: 5mm; page p1 { layer bg { rect r1 { at: 0mm 0mm; size: 210mm 297mm; } } } }"#;
        let json = compile_to_gir_json(src).expect("should compile");
        assert!(json.contains("\"gir_version\":\"0.2\""));
        assert!(json.contains("\"gsl_version\":\"0.2\""));
        assert!(json.contains("\"document\":{"));
        assert!(json.contains("\"id\":\"poster\""));
        assert!(json.contains("\"size_mm\":[210,297]"));
        assert!(json.contains("\"bleed_mm\":3"));
        assert!(json.contains("\"safe_inset_mm\":5"));
        assert!(json.contains("\"id\":\"r1\""));
    }

    #[test]
    fn compiles_legacy_at_syntax_and_escapes_control_chars() {
        let src = "@doc card { @page front { @layer art { rect r1 { label: \"a\x07b\x08c\"; } } } }";
        let json = compile_to_gir_json(src).expect("should compile");
        assert!(json.contains("\"id\":\"card\""));
        assert!(json.contains("\\u0007"));
        assert!(json.contains("\\b"));
    }

    #[test]
    fn renders_native_rust_svg() {
        let src = r#"document card { size: 90mm 55mm; page front { layer bg { rect r1 { at: 0mm 0mm; size: 90mm 55mm; fill: #0f172a; rotate: -10deg; } text t1 { at: 6mm 10mm; content: "HELLO RUST"; font-size: 14pt; fill: white; } } } }"#;
        let svg = compile_to_svg(src).expect("should render svg");
        assert!(svg.contains("<svg "));
        assert!(svg.contains("width=\"90mm\" height=\"55mm\""));
        assert!(svg.contains("id=\"r1\""));
        assert!(svg.contains("transform=\"rotate(-10.000 45 27.5)\""));
        assert!(svg.contains("HELLO RUST"));
    }

    #[test]
    fn renders_polygon_and_star_svg() {
        let src = r#"document shapes { size: 120mm 80mm; page p { layer l { polygon hex { at: 30mm 40mm; sides: 6; radius: 15mm; fill: #2563eb; } star s1 { at: 80mm 40mm; sides: 5; inner-radius: 8mm; outer-radius: 18mm; fill: #f59e0b; } } } }"#;
        let svg = compile_to_svg(src).expect("should render shapes");
        assert!(svg.contains("<path id=\"hex\""));
        assert!(svg.contains("<path id=\"s1\""));
        assert!(svg.contains(" Z\""));
    }

    #[test]
    fn renders_gradients_svg() {
        let src = r#"document gdoc { size: 100mm 60mm; page p { layer l { rect hero { at: 0mm 0mm; size: 100mm 60mm; fill: linear-gradient(135deg, #1e3a8a, #3b82f6); } circle glow { at: 50mm 30mm; radius: 20mm; fill: radial-gradient(#ffffff, #3b82f6); } } } }"#;
        let svg = compile_to_svg(src).expect("should render gradients");
        assert!(svg.contains("<defs>"));
        assert!(svg.contains("<linearGradient id=\"grad_hero\""));
        assert!(svg.contains("<radialGradient id=\"grad_glow\""));
        assert!(svg.contains("fill=\"url(#grad_hero)\""));
        assert!(svg.contains("fill=\"url(#grad_glow)\""));
    }

    #[test]
    fn renders_shadow_and_table_svg() {
        let src = r#"document inv { size: 210mm 297mm; page p { layer l { rect card { at: 10mm 10mm; size: 190mm 40mm; fill: #ffffff; shadow: 1.5mm 2mm 4mm rgba(0, 0, 0, 0.25); } table items { at: 10mm 60mm; size: 190mm 30mm; header-fill: #0f172a; header-color: #ffffff; rows: "Item | Qty | Total\nPoster | 10 | 120.00"; } } } }"#;
        let svg = compile_to_svg(src).expect("should render shadow and table");
        assert!(svg.contains("<filter id=\"shd_card\""));
        assert!(svg.contains("<feDropShadow dx=\"1.500\" dy=\"2.000\" stdDeviation=\"2.000\" flood-color=\"#000000\" flood-opacity=\"0.250\""));
        assert!(svg.contains("filter=\"url(#shd_card)\""));
        assert!(svg.contains("<g id=\"items\">"));
        assert!(svg.contains(">Item</text>"));
        assert!(svg.contains(">120.00</text>"));
    }

    #[test]
    fn renders_blend_modes_and_multipage_svg() {
        let src = r#"document deck { size: 100mm 60mm; page cover { layer hero { blend: multiply; opacity: 0.85; rect r1 { at: 0mm 0mm; size: 100mm 60mm; fill: #0ea5e9; blend: screen; } } } page back { layer info { text t2 { at: 10mm 20mm; content: "PAGE TWO"; font-size: 12pt; fill: #111827; } } } }"#;
        let svg_p0 = compile_to_svg_page(src, None).expect("page 0");
        assert!(svg_p0.contains("data-page-id=\"cover\""));
        assert!(svg_p0.contains("id=\"layer-hero\" opacity=\"0.850\" style=\"mix-blend-mode:multiply\""));
        assert!(svg_p0.contains("style=\"mix-blend-mode:screen\""));

        let svg_by_id = compile_to_svg_page(src, Some("back")).expect("page back");
        assert!(svg_by_id.contains("data-page-id=\"back\""));
        assert!(svg_by_id.contains("PAGE TWO"));

        let svg_by_idx = compile_to_svg_page(src, Some("1")).expect("page index 1");
        assert!(svg_by_idx.contains("PAGE TWO"));

        assert!(compile_to_svg_page(src, Some("missing")).is_err());
    }
}
