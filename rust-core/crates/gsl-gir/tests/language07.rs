use gsl_gir::{compile_to_gir_json, compile_to_svg};
use gsl_syntax::parse_document;

#[test]
fn label_expands_both_instances_and_resolves_frames() {
    let source = include_str!("../../../../examples/multilingual/label.gsl");
    let doc = parse_document(source).unwrap();
    let nodes = &doc.pages[0].layers[0].nodes;
    assert!(nodes[1]
        .props
        .iter()
        .any(|p| p.key == "at" && p.value == "8mm 23mm"));
    assert!(nodes[1]
        .props
        .iter()
        .any(|p| p.key == "size" && p.value == "134mm 12mm"));
    let svg = compile_to_svg(source).unwrap();
    for expected in [
        r#"id="small" transform="translate(8,42)""#,
        r#"id="large" transform="translate(44,42)""#,
        "small__amount",
        "large__amount",
        "₹ 100",
        "₹ 200",
        "#0a66b8",
        "Noto Sans Meetei Mayek",
        r#"direction="rtl""#,
    ] {
        assert!(svg.contains(expected), "{expected}");
    }
    let json = compile_to_gir_json(source).unwrap();
    assert!(!json.contains("brand.ink"));
    assert!(json.contains("large__background"));
}

#[test]
fn forward_edges_and_literal_strings() {
    let source = r#"@tokens t { pad: t.gap; gap: 2mm; }
 document d {page p {rect a {left: b.right - 1mm; top: t.pad;} rect b {size: 1cm 2mm;} text title {content: "t.pad";}}}"#;
    let svg = compile_to_svg(source).unwrap();
    assert!(svg.contains(r#"id="a" x="9" y="2""#));
    assert!(svg.contains(r#"id="b" x="0" y="0" width="10" height="2""#));
    assert!(svg.contains(">t.pad</text>"));
}

#[test]
fn invalid_definitions_and_frames_fail_before_rendering() {
    for source in [
 "@tokens t { a: t.b; b: t.a; } document d {}",
 "@tokens t { a: 2mm; } document d {page p {rect a {at: t.no 2mm;}}}",
 "@component c(x) {rect r {fill: x;}} document d {page p {instance a {component: c;}}}",
 "@component c() {instance child {component: c;}} document d {page p {instance a {component: c;}}}",
 "document d {page p {rect a {left: b.left;} rect b {left: a.left;}}}",
 "document d {page p {rect a {at: 1mm 2mm; top: 3mm;}}}",
 "document d {page p {rect a {top: missing.bottom;}}}"
 ]{assert!(compile_to_svg(source).is_err(),"{source}");}
}

#[test]
fn gir_reader_rejects_invalid_or_unsupported_artwork() {
    use gsl_gir::gir_to_svg_page;
    assert!(gir_to_svg_page("{}", None).is_err());
    let json = compile_to_gir_json("document d {page p {image logo {}}}").unwrap();
    assert!(gir_to_svg_page(&json, None).unwrap_err().contains("logo"));
}

#[test]
fn native_roundtrip_preserves_page_selector() {
    let json = compile_to_gir_json(
        "document d {page a {} page b {size: 32mm 50mm; rect box {size: 10mm 10mm;}}}",
    )
    .unwrap();
    let svg = gsl_gir::gir_to_svg_page(&json, Some("b")).unwrap();
    assert!(svg.contains(r#"viewBox="0 0 32 50""#));
    assert!(svg.contains(r#"id="box""#));
}

#[test]
fn malformed_effects_fail_both_outputs() {
    for prop in ["fill: linear-gradient(90deg, red)", "shadow: 1mm black"] {
        let src = format!("@version 0.7; document demo {{ size: 30mm 30mm; page p {{ layer art {{ rect box {{ size: 10mm 10mm; {prop}; }} }} }} }}");
        assert!(compile_to_gir_json(&src).is_err());
        assert!(compile_to_svg(&src).is_err());
    }
}

#[test]
fn plate_references_must_resolve_once() {
    let src = include_str!("../../../../examples/packaging_label/label.gsl");
    assert!(parse_document(src).is_ok());
    assert!(parse_document(&src.replace("@plate die-cut", "@plate missing")).is_err());
    assert!(parse_document(&src.replace(
        "document packaging_label",
        "@plate die-cut { type: cutting; } document packaging_label"
    ))
    .is_err());
}

#[test]
fn reject_lossy_symbol_data() {
    for (kind, value) in [
        ("barcode", "café"),
        ("qrcode", ""),
        ("qrcode", &"é".repeat(1477)),
    ] {
        let src = format!(
            r#"document d {{ page p {{ {kind} code {{ size: 40mm 40mm; data: "{value}"; }} }} }}"#
        );
        assert!(compile_to_gir_json(&src).is_err());
        assert!(compile_to_svg(&src).is_err());
    }
}

#[test]
fn legacy_templates_and_master_errors() {
    for source in [
        "@template t {use t {}} document demo {page p {use t {}}}",
        "document demo {page p {master: unknown;}}",
        "document demo {page p {use unknown {}}}",
    ] {
        assert!(compile_to_gir_json(source).is_err());
    }
    let source = include_str!("../../../../examples/multipage_booklet/booklet.gsl");
    let svg = gsl_gir::compile_to_svg_page(source, Some("cover")).unwrap();
    assert!(svg.contains("Trim Precision"));
    assert!(svg.contains("use_spec_card_2__box"));
}
