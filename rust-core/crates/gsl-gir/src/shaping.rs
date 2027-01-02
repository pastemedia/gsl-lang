//! Shape complex text in font-independent coordinates and emit SVG glyph paths.
use super::{prop_val, NodeAst};
use cosmic_text::{Attrs, Family, FeatureTag, FontFeatures, FontSystem, Weight, Wrap};
use std::fmt::Write;
use ttf_parser::{GlyphId, OutlineBuilder};

struct Path<'a> {
    d: &'a mut String,
    x: f32,
    y: f32,
    scale: f32,
}
impl Path<'_> {
    fn point(&mut self, op: char, x: f32, y: f32) {
        let _ = write!(
            self.d,
            "{op}{:.5} {:.5}",
            self.x + x * self.scale,
            self.y - y * self.scale
        );
    }
}
impl OutlineBuilder for Path<'_> {
    fn move_to(&mut self, x: f32, y: f32) {
        self.point('M', x, y)
    }
    fn line_to(&mut self, x: f32, y: f32) {
        self.point('L', x, y)
    }
    fn quad_to(&mut self, a: f32, b: f32, x: f32, y: f32) {
        self.point('Q', a, b);
        self.point(' ', x, y)
    }
    fn curve_to(&mut self, a: f32, b: f32, c: f32, d: f32, x: f32, y: f32) {
        self.point('C', a, b);
        self.point(' ', c, d);
        self.point(' ', x, y)
    }
    fn close(&mut self) {
        self.d.push('Z')
    }
}

pub(super) fn weight(n: &NodeAst) -> u16 {
    match prop_val(n, "font-weight") {
        Some("bold") => 700,
        Some(s) => s.parse().unwrap_or(400),
        None => 400,
    }
}
pub(super) fn families(n: &NodeAst) -> String {
    prop_val(n, "font-family")
        .unwrap_or("Noto Sans")
        .split(',')
        .map(|f| f.trim().trim_matches('"'))
        .collect::<Vec<_>>()
        .join(", ")
}

pub(super) fn outline(
    fonts: &mut Option<FontSystem>,
    n: &NodeAst,
    text: &str,
    size: f64,
) -> Option<String> {
    if prop_val(n, "@selectable").is_some() {
        return None;
    }
    let lines = prop_val(n, "@lines");
    let text = prop_val(n, "@shape-text").or(lines).unwrap_or(text);
    let offset = prop_val(n, "@shape-offset")
        .and_then(|v| v.parse::<f32>().ok())
        .unwrap_or(0.);
    let direction = prop_val(n, "direction").unwrap_or("auto");
    let features = prop_val(n, "font-features").unwrap_or("").trim_matches('"');
    let names = families(n);
    let axes = gsl_syntax::variations::Axes::parse(
        prop_val(n, "font-variations"),
        prop_val(n, "font-optical-sizing"),
        size,
        weight(n),
    )
    .ok()?;
    let simple = axes.is_empty()
        && weight(n) == 400
        && prop_val(n, "text-align").unwrap_or("left") == "left"
        && text.is_ascii()
        && features.is_empty()
        && direction == "auto"
        && !names.contains(',');
    if size <= 0. || (simple && prop_val(n, "size").is_none() && !text.contains('\n')) {
        return None;
    }
    // WebAssembly has no system font directory. Let the SVG host shape text.
    if cfg!(target_arch = "wasm32") {
        return None;
    }
    let system = fonts.get_or_insert_with(FontSystem::new);
    system.db().faces().next()?;
    let family = names
        .split(", ")
        .find(|name| {
            system
                .db()
                .faces()
                .any(|f| f.families.iter().any(|(s, _)| s == name))
        })
        .unwrap_or("Noto Sans");
    let mut settings = FontFeatures::new();
    for item in features.split(',').filter(|v| !v.is_empty()) {
        let (tag, value) = item.trim().split_once('=').unwrap_or((item.trim(), "1"));
        settings.set(
            FeatureTag::new(tag.as_bytes().try_into().ok()?),
            value.parse().ok()?,
        );
    }
    let attrs = Attrs::new()
        .family(Family::Name(family))
        .weight(Weight(weight(n)))
        .letter_spacing((super::parse_one_mm(prop_val(n, "letter-spacing"), 0.) / size) as f32)
        .font_features(settings);
    let (x, y) = super::parse_two_mm(prop_val(n, "at"), (0., 0.));
    let (width, _) = super::parse_two_mm(prop_val(n, "size"), (0., 0.));
    let scale = size as f32 / 128.;
    let line_height = prop_val(n, "line-height")
        .and_then(|v| v.parse::<f32>().ok())
        .filter(|h| *h > 0.)
        .unwrap_or(1.25);
    let mark = match direction {
        "rtl" => "\u{200f}",
        "ltr" => "\u{200e}",
        _ => "",
    };
    let marked = text
        .split('\n')
        .map(|s| format!("{mark}{s}"))
        .collect::<Vec<_>>()
        .join("\n");
    let buffer = axes.layout(
        system,
        &marked,
        &attrs,
        (width > 0.).then_some(width as f32 / scale),
        if lines.is_some() {
            Wrap::None
        } else {
            Wrap::WordOrGlyph
        },
        128. * line_height,
    );
    if simple && buffer.rows().nth(1).is_none() {
        return None;
    }
    let mut d = String::new();
    for (i, (line_w, glyphs)) in buffer.rows().enumerate() {
        let start = glyphs.iter().map(|g| g.x).reduce(f32::min).unwrap_or(0.);
        let gap = if width > 0. {
            width as f32 - line_w * scale
        } else {
            0.
        };
        let shift = match prop_val(n, "text-align") {
            Some("center") => gap / 2.,
            Some("right") => gap,
            _ => 0.,
        };
        let shift = shift - offset;
        let decoration = match prop_val(n, "text-decoration") {
            Some("underline") => Some(0.12),
            Some("line-through") => Some(-0.3),
            _ => None,
        };
        if let Some(dy) = decoration {
            let left = x as f32 + shift;
            let top = y as f32 + (0.85 + i as f32 * line_height + dy) * size as f32;
            let right = left + line_w * scale;
            let bottom = top + size as f32 * 0.055;
            let _ = write!(
                d,
                "M{left} {top}L{right} {top}L{right} {bottom}L{left} {bottom}Z"
            );
        }
        for group in glyphs.chunk_by(|a, b| a.font_id == b.font_id) {
            let font = system.get_font(group[0].font_id)?;
            let face = axes.face(system, &font)?;
            for g in group {
                if g.glyph_id == 0 {
                    return None;
                }

                let mut path = Path {
                    d: &mut d,
                    x: x as f32 + shift + (g.x - start + g.x_offset * g.font_size) * scale,
                    y: y as f32
                        + (0.85 + i as f32 * line_height) * size as f32
                        + (g.y - g.y_offset * g.font_size) * scale,
                    scale: size as f32 / face.units_per_em() as f32,
                };
                face.outline_glyph(GlyphId(g.glyph_id), &mut path);
            }
        }
    }
    (!d.is_empty()).then_some(d)
}

pub(super) fn content(n: &NodeAst) -> String {
    let text = gsl_syntax::string_content(prop_val(n, "content").unwrap_or(""));
    gsl_syntax::transform_text(text, prop_val(n, "text-transform"))
}
