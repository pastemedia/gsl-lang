//! One variable-font instance for line breaking, cursive edges and glyph paths.
use cosmic_text::{
    Attrs, AttrsList, Buffer, Font, FontSystem, LayoutGlyph, LayoutLine, Metrics, ShapeLine,
    Shaping, Wrap,
};
use rustybuzz::{self as rb, Variation};
use ttf_parser::Tag;

#[derive(Default)]
pub struct Axes(Vec<Variation>);

impl Axes {
    pub fn parse(
        raw: Option<&str>,
        optical: Option<&str>,
        size_mm: f64,
        weight: u16,
    ) -> Result<Self, String> {
        let mut axes = Self::default();
        if let Some(raw) = raw {
            let value = raw
                .strip_prefix('"')
                .and_then(|s| s.strip_suffix('"'))
                .ok_or("Expected quoted font-variations")?;
            for item in value.split(',') {
                let (tag, coord) = item
                    .trim()
                    .split_once('=')
                    .ok_or("Expected font-variations like wdth=90,wght=550")?;
                if !tag.bytes().all(|c| c.is_ascii_alphanumeric())
                    || tag.len() != 4
                    || axes.0.len() >= 32
                {
                    return Err("Expected up to 32 four-character variation tags".into());
                }
                let tag = Tag::from_bytes(tag.as_bytes().try_into().unwrap());
                if axes.0.iter().any(|a| a.tag == tag) {
                    return Err("Duplicate variation axis".into());
                }
                let value = coord
                    .parse::<f32>()
                    .ok()
                    .filter(|v| v.is_finite() && v.abs() <= 65536.)
                    .ok_or("Invalid variation coordinate")?;
                axes.0.push(Variation { tag, value });
            }
        }
        match optical {
            Some("auto") => axes.default_axis(b"opsz", (size_mm * 72. / 25.4) as f32),
            Some("none") | None => (),
            _ => return Err("Expected font-optical-sizing: auto or none".into()),
        }
        if !axes.is_empty() {
            axes.default_axis(b"wght", weight as f32);
        }
        Ok(axes)
    }

    fn default_axis(&mut self, name: &[u8; 4], value: f32) {
        let tag = Tag::from_bytes(name);
        if !self.0.iter().any(|a| a.tag == tag) {
            self.0.push(Variation { tag, value });
        }
    }

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    // Only validated ASCII tags and numeric coordinates enter SVG styles.
    pub fn css(&self) -> String {
        self.0
            .iter()
            .map(|axis| format!("'{}' {}", axis.tag, axis.value))
            .collect::<Vec<_>>()
            .join(", ")
    }

    // The parser bundled with Cosmic Text 0.14 remaps all avar coordinates
    // on each axis assignment. Use the per-axis mapping for both passes.
    pub fn face<'a>(&self, fonts: &FontSystem, font: &'a Font) -> Option<rb::Face<'a>> {
        let index = fonts.db().face(font.id())?.index;
        let mut face = rb::Face::from_slice(font.data(), index)?;
        face.set_variations(&self.0);
        Some(face)
    }

    pub fn layout(
        &self,
        fonts: &mut FontSystem,
        text: &str,
        attrs: &Attrs,
        width: Option<f32>,
        wrap: Wrap,
        height: f32,
    ) -> Lines {
        if self.is_empty() {
            let mut buffer = Buffer::new(fonts, Metrics::new(128., height));
            buffer.set_size(fonts, width, None);
            buffer.set_wrap(fonts, wrap);
            buffer.set_text(fonts, text, attrs, Shaping::Advanced);
            buffer.shape_until_scroll(fonts, false);
            return Lines {
                buffer: Some(buffer),
                varied: Vec::new(),
            };
        }
        let features: Vec<_> = attrs
            .font_features
            .features
            .iter()
            .map(|f| rb::Feature::new(Tag::from_bytes(f.tag.as_bytes()), f.value, ..))
            .collect();
        let mut varied = Vec::new();
        for paragraph in text.split('\n') {
            let mut line = ShapeLine::new(
                fonts,
                paragraph,
                &AttrsList::new(attrs),
                Shaping::Advanced,
                8,
            );
            // Cosmic Text supplies bidi levels, fallback faces and break opportunities.
            // Re-shape contiguous variable-font clusters before fitting lines.
            for span in &mut line.spans {
                let rtl = span.level.is_rtl();
                for word in &mut span.words {
                    let mut result = Vec::with_capacity(word.glyphs.len());
                    for group in word.glyphs.chunk_by(|a, b| a.font_id == b.font_id) {
                        let Some(font) = fonts
                            .get_font(group[0].font_id)
                            .filter(|f| f.rustybuzz().is_variable())
                        else {
                            result.extend_from_slice(group);
                            continue;
                        };
                        let start = group.iter().map(|g| g.start).min().unwrap();
                        let end = group.iter().map(|g| g.end).max().unwrap();
                        let run = &paragraph[start..end];
                        if run.contains('\t') || group.iter().any(|g| g.glyph_id == 0) {
                            result.extend_from_slice(group);
                            continue;
                        }
                        let Some(face) = self.face(fonts, &font) else {
                            result.extend_from_slice(group);
                            continue;
                        };
                        let mut buffer = rb::UnicodeBuffer::new();
                        buffer.push_str(run);
                        buffer.set_direction(if rtl {
                            rb::Direction::RightToLeft
                        } else {
                            rb::Direction::LeftToRight
                        });
                        buffer.guess_segment_properties();
                        let shaped = rb::shape(&face, &features, buffer);
                        let em = face.units_per_em() as f32;
                        let first = result.len();
                        for (info, pos) in shaped.glyph_infos().iter().zip(shaped.glyph_positions())
                        {
                            let mut g = group[0].clone();
                            g.glyph_id = info.glyph_id as u16;
                            g.start = start + info.cluster as usize;
                            g.x_advance = pos.x_advance as f32 / em
                                + attrs.letter_spacing_opt.map_or(0., |s| s.0);
                            g.y_advance = pos.y_advance as f32 / em;
                            g.x_offset = pos.x_offset as f32 / em;
                            g.y_offset = pos.y_offset as f32 / em;
                            result.push(g);
                        }
                        let glyphs = &mut result[first..];
                        // Assign the same source range to every glyph in a cluster.
                        let mut next = end;
                        let mut previous = end;
                        for i in 0..glyphs.len() {
                            let index = if rtl { i } else { glyphs.len() - 1 - i };
                            let g = &mut glyphs[index];
                            if g.start != previous {
                                next = previous;
                                previous = g.start;
                            }
                            g.end = next;
                        }
                        if line.rtl {
                            glyphs.reverse();
                        }
                    }
                    word.glyphs = result;
                }
            }
            varied.extend(line.layout(128., width, wrap, None, None));
        }
        Lines {
            buffer: None,
            varied,
        }
    }
}

pub struct Lines {
    buffer: Option<Buffer>,
    varied: Vec<LayoutLine>,
}
impl Lines {
    pub fn rows(&self) -> impl Iterator<Item = (f32, &[LayoutGlyph])> {
        self.buffer
            .iter()
            .flat_map(|b| b.layout_runs().map(|r| (r.line_w, r.glyphs)))
            .chain(self.varied.iter().map(|r| (r.w, r.glyphs.as_slice())))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn explicit_axes_override_automatic_values() {
        let axes = Axes::parse(
            Some("\"opsz=12,wdth=80,wght=550\""),
            Some("auto"),
            25.4,
            400,
        )
        .unwrap();
        assert_eq!(axes.0.len(), 3);
        assert_eq!(axes.0[0].value, 12.);
        assert_eq!(
            Axes::parse(None, Some("auto"), 25.4, 400).unwrap().0[0].value,
            72.
        );
        for invalid in ["wdth=3", "\"bad=1\"", "\"wdth=NaN\"", "\"wdth=3,wdth=5\""] {
            assert!(Axes::parse(Some(invalid), None, 5., 400).is_err());
        }
    }
}
