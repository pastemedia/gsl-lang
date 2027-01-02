//! Sample the stroke at both advance edges of a shaped run. Coordinates
//! are relative to the baseline, in em units with positive y downwards.
use cosmic_text::{FontSystem, LayoutGlyph};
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
fn bands(mut hits: Crossings) -> Vec<(f64, f64)> {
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
            centres.push(((top + y) * 0.5, y - top));
        }
    }
    centres
}

#[derive(Clone, Copy)]
pub(super) struct Stroke {
    pub(super) y: f64,
    thickness: f64,
    support: u8,
}

fn candidates(samples: [Crossings; 3], size: f64) -> Vec<Stroke> {
    let [outer, middle, inner] = samples.map(bands);
    middle
        .into_iter()
        .filter_map(|(y, thickness)| {
            let support = [&outer, &inner]
                .iter()
                .filter(|section| section.iter().any(|(other, _)| (other - y).abs() <= 0.025))
                .count() as u8;
            (support > 0).then_some(Stroke {
                y: y * size,
                thickness: thickness * size,
                support,
            })
        })
        .collect()
}

// Rank compatible pairs in physical units, allowing for different font sizes.
// A weakly supported edge costs 0.02 em. Do not move a run on a near tie.
pub(super) fn join_shift(outgoing: &[Stroke], incoming: &[Stroke], size: f64) -> f64 {
    let (mut best, mut second, mut shift) = (f64::INFINITY, f64::INFINITY, 0.);
    for a in outgoing {
        for b in incoming {
            let dy = a.y - b.y;
            if dy.abs() > 0.16 * size {
                continue;
            }
            let score = dy.abs()
                + 0.5 * (a.thickness - b.thickness).abs()
                + 0.02 * size * f64::from(4 - a.support - b.support);
            if score < best {
                second = best;
                best = score;
                shift = dy;
            } else {
                second = second.min(score);
            }
        }
    }
    if second - best > 0.02 * size {
        shift
    } else {
        0.
    }
}

pub(super) fn anchors(
    fonts: &mut FontSystem,
    glyphs: &[LayoutGlyph],
    line_w: f32,
    size: f64,
    axes: &crate::variations::Axes,
) -> [Vec<Stroke>; 2] {
    let origin = glyphs
        .iter()
        .map(|g| g.x)
        .reduce(f32::min)
        .unwrap_or_default();
    let width = line_w as f64 / 128.;
    let mut hits: [[Crossings; 3]; 2] = Default::default();
    for glyph in glyphs {
        let x = ((glyph.x - origin) / 128. + glyph.x_offset) as f64;
        if x > 0.1 && x + (glyph.w as f64 / 128.) < width - 0.1 {
            continue;
        }
        let Some(font) = fonts.get_font(glyph.font_id) else {
            continue;
        };
        let Some(face) = axes.face(fonts, &font) else {
            continue;
        };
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
    hits.map(|samples| candidates(samples, size))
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
        let single = candidates([stroke.clone(), dotted, stroke], 1.);
        assert!((single[0].y + 0.04).abs() < 1e-8);
        let counter = vec![(-0.3, 1), (-0.22, -1), (-0.1, 1), (0.02, -1)];
        let double = candidates([counter.clone(), counter.clone(), counter], 1.);
        let other = [Stroke {
            y: -0.08,
            thickness: 0.12,
            support: 2,
        }];
        assert_eq!(double.len(), 2);
        assert!((join_shift(&double, &other, 1.) - 0.04).abs() < 1e-8);
        assert!((join_shift(&other, &double, 1.) + 0.04).abs() < 1e-8);
        let tied = [
            Stroke {
                y: -0.11,
                ..other[0]
            },
            Stroke {
                y: -0.05,
                ..other[0]
            },
        ];
        assert_eq!(join_shift(&tied, &other, 1.), 0.);
    }
}
