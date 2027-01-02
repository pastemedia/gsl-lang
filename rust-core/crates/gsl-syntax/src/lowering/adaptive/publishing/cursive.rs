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

type Crossings = Vec<(f64, i32)>;

// Follow the nonzero fill rule so overlapping contours form one ink band.
// An opposite-winding counter splits a band instead of filling its hole.
fn bands(mut hits: Crossings) -> Vec<f64> {
    hits.sort_by(|a, b| a.0.total_cmp(&b.0));
    let mut winding = 0;
    let mut top = 0.;
    let mut centres = vec![];
    for (y, delta) in hits {
        if winding == 0 {
            top = y;
        }
        winding += delta;
        if winding == 0 && top >= -0.35 && y <= 0.15 && (0.008..=0.24).contains(&(y - top)) {
            centres.push((top + y) * 0.5);
        }
    }
    centres
}

fn centre(samples: [Crossings; 3]) -> Option<f64> {
    let [outer, middle, inner] = samples.map(bands);
    // Only accept a single stroke that continues into a neighbouring slice.
    let mut candidates = middle.into_iter().filter(|y| {
        outer
            .iter()
            .chain(&inner)
            .any(|other| (other - y).abs() <= 0.025)
    });
    let y = candidates.next()?;
    candidates.next().is_none().then_some(y)
}

pub(super) fn anchors(fonts: &mut FontSystem, run: &LayoutRun<'_>, size: f64) -> [Option<f64>; 2] {
    let origin = run
        .glyphs
        .iter()
        .map(|g| g.x)
        .reduce(f32::min)
        .unwrap_or_default();
    let width = run.line_w as f64 / 128.;
    let mut hits: [[Crossings; 3]; 2] = Default::default();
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
            for (i, inset) in [0.006, 0.012, 0.024].into_iter().enumerate() {
                for (side, sample) in [inset, width - inset].into_iter().enumerate() {
                    let at = (sample - x) * em;
                    if (prev.x <= at) != (next.x <= at) {
                        let y = prev.y + (next.y - prev.y) * (at - prev.x) / (next.x - prev.x);
                        let delta = if next.x > prev.x { 1 } else { -1 };
                        hits[side][i]
                            .push(((glyph.y / 128. - glyph.y_offset) as f64 - y / em, delta));
                    }
                }
            }
            prev = next;
        });
    }
    hits.map(|samples| centre(samples).map(|value| value * size))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn contours_and_counters() {
        let dotted = vec![
            (-0.6, 1),
            (-0.5, -1),
            (-0.1, 1),
            (-0.03, 1),
            (0., -1),
            (0.02, -1),
        ];
        let stroke = vec![(-0.1, 1), (0.02, -1)];
        assert!((centre([stroke.clone(), dotted, vec![]]).unwrap() + 0.04).abs() < 1e-8);
        let counter = vec![(-0.3, 1), (-0.22, -1), (-0.1, 1), (0.02, -1)];
        assert!(centre([counter.clone(), counter.clone(), counter.clone()]).is_none());
        assert!(centre([stroke.clone(), counter, stroke]).is_some());
    }
}
