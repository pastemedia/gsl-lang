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

pub fn document_to_gir_json(doc: &DocumentAst) -> String {
    let pages: Vec<String> = doc.pages.iter().map(page_to_json).collect();
    format!(
        "{{\"gir_version\":\"0.5\",\"id\":\"{}\",\"pages\":[{}]}}",
        escape_json(&doc.id),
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
    fn compiles_poster_to_gir_json() {
        let src = r#"@doc poster { @page p1 { @layer bg { rect r1 { at: 0mm 0mm; size: 210mm 297mm; } } } }"#;
        let json = compile_to_gir_json(src).expect("should compile");
        assert!(json.contains("\"gir_version\":\"0.5\""));
        assert!(json.contains("\"id\":\"poster\""));
        assert!(json.contains("\"id\":\"r1\""));
    }

    #[test]
    fn compiles_canonical_syntax_and_escapes_control_chars() {
        let src = "document card { page front { layer art { rect r1 { label: \"a\x07b\x08c\"; } } } }";
        let json = compile_to_gir_json(src).expect("should compile");
        assert!(json.contains("\"id\":\"card\""));
        assert!(json.contains("\\u0007"));
        assert!(json.contains("\\b"));
    }
}
