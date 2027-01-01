//! Zero-dependency GSL GIR compiler in Rust.

use gsl_syntax::{parse_document, DocumentAst, LayerAst, NodeAst, PageAst};

fn escape_json(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\x08' => out.push_str("\\b"),
            '\x0c' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                out.push_str(&format!("\\u{:04x}", c as u32));
            }
            c => out.push(c),
        }
    }
    out
}

fn node_to_json(n: &NodeAst) -> String {
    let props: Vec<String> = n
        .props
        .iter()
        .map(|p| format!("\"{}\":\"{}\"", escape_json(&p.key), escape_json(&p.value)))
        .collect();
    let children: Vec<String> = n.children.iter().map(node_to_json).collect();
    format!(
        "{{\"kind\":\"{}\",\"id\":\"{}\",\"props\":{{{}}},\"children\":[{}]}}",
        escape_json(&n.kind),
        escape_json(&n.id),
        props.join(","),
        children.join(",")
    )
}

fn layer_to_json(l: &LayerAst) -> String {
    let nodes: Vec<String> = l.nodes.iter().map(node_to_json).collect();
    format!(
        "{{\"id\":\"{}\",\"is_plate\":{},\"nodes\":[{}]}}",
        escape_json(&l.id),
        if l.is_plate { "true" } else { "false" },
        nodes.join(",")
    )
}

fn page_to_json(p: &PageAst) -> String {
    let layers: Vec<String> = p.layers.iter().map(layer_to_json).collect();
    format!(
        "{{\"id\":\"{}\",\"layers\":[{}]}}",
        escape_json(&p.id),
        layers.join(",")
    )
}

fn parse_mm_pair(doc: &DocumentAst, key: &str, default_val: (f64, f64)) -> (f64, f64) {
    if let Some(prop) = doc.props.iter().find(|p| p.key == key) {
        let nums: Vec<f64> = prop
            .value
            .split_whitespace()
            .filter_map(|tok| {
                let s = tok.trim_end_matches("mm");
                s.parse::<f64>().ok()
            })
            .collect();
        if nums.len() >= 2 {
            return (nums[0], nums[1]);
        }
    }
    default_val
}

fn parse_scalar_prop(doc: &DocumentAst, key: &str, suffix: &str, default_val: f64) -> f64 {
    doc.props
        .iter()
        .find(|p| p.key == key)
        .and_then(|p| p.value.trim().trim_end_matches(suffix).parse::<f64>().ok())
        .unwrap_or(default_val)
}

pub fn document_to_gir_json(doc: &DocumentAst) -> String {
    let pages: Vec<String> = doc.pages.iter().map(page_to_json).collect();
    let (w_mm, h_mm) = parse_mm_pair(doc, "size", (210.0, 297.0));
    let bleed_mm = parse_scalar_prop(doc, "bleed", "mm", 0.0);
    let safe_inset_mm = parse_scalar_prop(doc, "safe-inset", "mm", 0.0);
    let preview_ppi = parse_scalar_prop(doc, "preview-ppi", "ppi", 144.0);
    format!(
        "{{\"gir_version\":\"0.2\",\"gsl_version\":\"0.5.0\",\"source_hash\":\"\",\"base_dir\":\".\",\"palettes\":{{}},\"plates\":{{}},\"document\":{{\"id\":\"{}\",\"size_mm\":[{},{}],\"bleed_mm\":{},\"safe_inset_mm\":{},\"preview_ppi\":{},\"working_profile\":null,\"pages\":[{}],\"outputs\":{{}}}}}}",
        escape_json(&doc.id),
        w_mm,
        h_mm,
        bleed_mm,
        safe_inset_mm,
        preview_ppi,
        pages.join(",")
    )
}

pub fn compile_to_gir_json(src: &str) -> Result<String, String> {
    let ast = parse_document(src)?;
    Ok(document_to_gir_json(&ast))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compiles_canonical_poster_to_unified_gir_v02() {
        let src = r#"document poster { size: 210mm 297mm; bleed: 3mm; safe-inset: 5mm; page p1 { layer bg { rect r1 { at: 0mm 0mm; size: 210mm 297mm; } } } }"#;
        let json = compile_to_gir_json(src).expect("should compile");
        assert!(json.contains("\"gir_version\":\"0.2\""));
        assert!(json.contains("\"gsl_version\":\"0.5.0\""));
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
}
