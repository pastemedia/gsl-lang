//! Render a bounded window of pages independently of the editable canvas.
use super::{edits, preview_options};
use base64::{engine::general_purpose::STANDARD, Engine};
use resvg::{tiny_skia, usvg};
use serde_json::{json, Value};
use std::path::Path;

// Use the compiled page tree so generated pages and nested frames are included.
pub(super) fn overflow(gir: &Value) -> Vec<Vec<&str>> {
    fn visit<'a>(node: &'a Value, ids: &mut Vec<&'a str>) {
        if node["visible"] == false || node["opacity"].as_f64() == Some(0.) {
            return;
        }
        if node["kind"] == "text" && gsl_gir::preflight::text_overflows(node) {
            ids.push(node["id"].as_str().unwrap_or(""));
        }
        for child in node["children"].as_array().into_iter().flatten() {
            visit(child, ids);
        }
    }
    gir["document"]["pages"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|page| {
            let mut ids = Vec::new();
            for layer in page["layers"].as_array().into_iter().flatten() {
                if layer["visible"] != false && layer["opacity"].as_f64() != Some(0.) {
                    for node in layer["nodes"].as_array().into_iter().flatten() {
                        visit(node, &mut ids);
                    }
                }
            }
            ids
        })
        .collect()
}

fn window(index: usize, count: usize, facing: bool) -> std::ops::Range<usize> {
    let (start, size) = if !facing {
        (index / 8 * 8, 8)
    } else if index == 0 {
        (0, 1)
    } else {
        (index - (index - 1) % 2, 2)
    };
    start..(start + size).min(count)
}

pub(super) fn render(payload: &Value, root: Option<&Path>) -> Result<Value, String> {
    let source = payload["source"].as_str().ok_or("Expected GSL source")?;
    let (variant, time) = preview_options(payload)?;
    let index = payload["page"]
        .as_u64()
        .and_then(|n| usize::try_from(n).ok())
        .ok_or("Expected zero-based page index")?;
    let facing = payload["facing"].as_bool().ok_or("Expected facing mode")?;
    let authored = edits::index(source)?.pages;
    let doc = gsl_syntax::parse_document_with_options(source, variant, time)?;
    if index >= doc.pages.len() {
        return Err("Page not found".into());
    }
    let mut fonts = None;
    let mut options = usvg::Options::default();
    // Only the project's SVG exporter resolves local assets and embeds them.
    options.image_href_resolver.resolve_string = Box::new(|_, _| None);
    let mut loaded = false;
    let mut pages = vec![];
    for i in window(index, doc.pages.len(), facing) {
        let page = &doc.pages[i];
        let (svg, _) =
            gsl_gir::document_to_svg_with_fonts(&doc, Some(&i.to_string()), root, 0., &mut fonts)?;
        if !loaded && svg.contains("<text ") {
            options.fontdb_mut().load_system_fonts();
            loaded = true;
        }
        let tree = usvg::Tree::from_str(&svg, &options).map_err(|e| e.to_string())?;
        let size = tree.size();
        let edge = if facing { 960. } else { 320. };
        let scale = edge / size.width().max(size.height());
        let pixels = |n: f32| (n * scale).round().clamp(1., edge) as u32;
        let mut pixmap = tiny_skia::Pixmap::new(pixels(size.width()), pixels(size.height()))
            .ok_or("Invalid preview dimensions")?;
        pixmap.fill(tiny_skia::Color::WHITE);
        resvg::render(
            &tree,
            tiny_skia::Transform::from_scale(scale, scale),
            &mut pixmap.as_mut(),
        );
        let png = pixmap.encode_png().map_err(|e| e.to_string())?;
        pages.push(json!({
            "id":page.id, "index":i, "authored":authored.contains_key(&page.id),
            "image":format!("data:image/png;base64,{}", STANDARD.encode(png))
        }));
    }
    Ok(json!({"ok":true, "pages":pages, "count":doc.pages.len()}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn overflow_follows_visible_frames_on_each_page() {
        let src = r#"@version 0.8; document d {
          page start {text fit {size:70mm 12mm; content:"Fits";}}
          page end {
            group hidden {visible:false; text ignore {size:10mm 1mm; content:"Hidden";}}
            group box {text tiny {size:30mm 2mm; content:"Clipped"; overflow:clip;}}
          }
        }"#;
        let result = super::super::compile(&json!({"source":src}), false, None).unwrap();
        assert_eq!(result["overflow"], json!([[], ["tiny"]]));
    }

    #[test]
    fn screen_spreads_keep_cover_and_unpaired_tail_single() {
        assert_eq!(window(0, 6, true), 0..1);
        assert_eq!(window(1, 6, true), 1..3);
        assert_eq!(window(2, 6, true), 1..3);
        assert_eq!(window(5, 6, true), 5..6);
        assert_eq!(window(7, 23, false), 0..8);
        assert_eq!(window(8, 10, false), 8..10);
    }

    #[test]
    fn renders_generated_pages_at_bounded_sizes() {
        let source = include_str!("../../../../../examples/adaptive/fieldnotes.gsl");
        let mut request = json!({"source":source, "page":0, "facing":false});
        let gallery = render(&request, None).unwrap();
        assert_eq!(gallery["count"], 2);
        let pages = gallery["pages"].as_array().unwrap();
        assert_eq!(pages[0]["authored"], true);
        assert_eq!(pages[1]["authored"], false);
        assert_eq!(pages[1]["index"], 1);
        assert_ne!(pages[0]["image"], pages[1]["image"]);
        let png = pages[0]["image"]
            .as_str()
            .unwrap()
            .strip_prefix("data:image/png;base64,")
            .unwrap();
        let bytes = STANDARD.decode(png).unwrap();
        let image = image::load_from_memory(&bytes).unwrap();
        assert_eq!(image.width(), 320);
        assert_eq!(image.height(), 220);
        request["page"] = json!(2);
        assert!(render(&request, None).is_err());
    }
}
