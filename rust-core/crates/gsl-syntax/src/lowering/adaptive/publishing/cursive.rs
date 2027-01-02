//! Sample the stroke at both advance edges of a shaped run. Coordinates
//! are relative to the baseline, in em units with positive y downwards.
use cosmic_text::{FontSystem, LayoutRun};
use kurbo::{flatten, BezPath, PathEl, Point};
use ttf_parser::{GlyphId, OutlineBuilder};

#[derive(Default)]
struct Outline(BezPath);

impl OutlineBuilder for Outline {
    fn move_to(&mut self, x: f32, y: f32) {
        self.0.move_to((x as f64, y as f64));
    }
    fn line_to(&mut self, x: f32, y: f32) {
        self.0.line_to((x as f64, y as f64));
    }
    fn quad_to(&mut self, x: f32, y: f32, a: f32, b: f32) {
        self.0.quad_to((x as f64, y as f64), (a as f64, b as f64));
    }
    fn curve_to(&mut self, x: f32, y: f32, a: f32, b: f32, c: f32, d: f32) {
        self.0.curve_to(
            (x as f64, y as f64),
            (a as f64, b as f64),
            (c as f64, d as f64),
        );
    }
    fn close(&mut self) {
        self.0.close_path();
    }
}

pub(super) fn anchors(fonts: &mut FontSystem, run: &LayoutRun<'_>, size: f64) -> [Option<f64>; 2] {
    let origin = run
        .glyphs
        .iter()
        .map(|g| g.x)
        .reduce(f32::min)
        .unwrap_or_default();
    let width = run.line_w as f64 / 128.;
    let mut hits = [vec![], vec![]];
    for glyph in run.glyphs {
        let x = ((glyph.x - origin) / 128. + glyph.x_offset) as f64;
        if x > 0.1 && x + (glyph.w as f64 / 128.) < width - 0.1 {
            continue;
        }
        let Some(font) = fonts.get_font(glyph.font_id) else {
            continue;
        };
        let face = font.rustybuzz();
        let em = face.units_per_em() as f64;
        let mut path = Outline::default();
        face.outline_glyph(GlyphId(glyph.glyph_id), &mut path);
        let mut first = Point::ZERO;
        let mut prev = first;
        flatten(path.0, em / 1024., |element| {
            let next = match element {
                PathEl::MoveTo(p) => {
                    first = p;
                    prev = p;
                    return;
                }
                PathEl::LineTo(p) => p,
                PathEl::ClosePath => first,
                _ => return,
            };
            for (side, sample) in [0.012, width - 0.012].into_iter().enumerate() {
                let at = (sample - x) * em;
                if (prev.x <= at) != (next.x <= at) {
                    let y = prev.y + (next.y - prev.y) * (at - prev.x) / (next.x - prev.x);
                    hits[side].push((glyph.y / 128. - glyph.y_offset) as f64 - y / em);
                }
            }
            prev = next;
        });
    }
    hits.map(|mut ys| {
        ys.sort_by(f64::total_cmp);
        // Ambiguous sections (dots, loops or multiple strokes) leave the baseline alone.
        match ys.as_slice() {
            [a, b] if *a >= -0.35 && *b <= 0.15 && b - a <= 0.24 => Some((a + b) * 0.5 * size),
            _ => None,
        }
    })
}
