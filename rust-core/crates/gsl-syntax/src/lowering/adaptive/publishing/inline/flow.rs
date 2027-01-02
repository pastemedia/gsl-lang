//! Keep shaping and logical order stable while rewrapping at each frame width.
use super::{HashMap, HashSet, Piece};

pub(super) struct Region {
    pub width: f64,
    pub height: f64,
    pub limits: [usize; 2],
}
pub(super) struct Slot {
    pub owner: usize,
    pub x: f64,
    pub y: f64,
    pub width: f64,
}
pub(super) struct Flow<'a> {
    pub exclusion: Option<&'a super::composition::Exclusion>,
    pub columns: usize,
    pub rtl: bool,
    pub gutter: f64,
    pub paginate: bool,
    pub indent: f64,
    pub hanging: f64,
    pub grid: Option<f64>,
    pub paragraph_gap: f64,
    pub default_step: f64,
    pub final_pass: bool,
    pub balance: bool,
}

struct Word {
    end: usize,
    width: f64,
    space: f64,
    step: f64,
    hard: bool,
    base: Option<bool>,
    dash: Option<f64>,
}
impl Flow<'_> {
    // Minimize line count first, then squared unused space (including
    // the last line). The suffix after a mandatory break is independent.
    fn balanced(&self, words: &[Word], width: f64) -> Result<Vec<(usize, f64, bool)>, String> {
        let mut costs = vec![(0usize, 0.0); words.len() + 1];
        let mut plan = vec![(0, 0., false); words.len()];
        let mut budget = 2_000_000usize;
        for start in (0..words.len()).rev() {
            let available = width
                - if words[start].base.is_some() {
                    self.indent
                } else {
                    self.hanging
                };
            let mut used = 0.;
            let mut step: f64 = 0.;
            let mut best = (usize::MAX, f64::INFINITY);
            for (i, word) in words.iter().enumerate().skip(start) {
                if i > start && word.hard {
                    break;
                }
                budget = budget
                    .checked_sub(1)
                    .ok_or("Too many candidate lines for text-wrap: balance")?;
                used += word.width
                    + if i > start || word.hard {
                        word.space
                    } else {
                        0.
                    };
                step = step.max(word.step);
                let slack = available - used - word.dash.unwrap_or(0.);
                // Keep an indivisible overlong word on its own line. Never
                // choose an overflowing discretionary break just to save a line.
                if slack >= 0. || (best.0 == usize::MAX && word.dash.is_none()) {
                    let tail = costs[i + 1];
                    let penalty = if word.dash.is_some() {
                        0.04 * width * width
                    } else {
                        0.
                    };
                    let score = (1 + tail.0, tail.1 + slack * slack + penalty);
                    if score <= best {
                        best = score;
                        plan[start] = (i + 1, step, slack >= 0.);
                    }
                }
                if (self.final_pass && word.dash.is_some())
                    || (used > available && best.0 != usize::MAX)
                {
                    break;
                }
            }
            if best.0 == usize::MAX {
                let row = self.row(words, start, width);
                plan[start] = row;
                best = (1 + costs[row.0].0, costs[row.0].1 + width * width);
            }
            costs[start] = best;
        }
        Ok(plan)
    }

    fn row(&self, words: &[Word], start: usize, width: f64) -> (usize, f64, bool) {
        let word = &words[start];
        let available = width
            - if word.base.is_some() {
                self.indent
            } else {
                self.hanging
            };
        let (mut used, mut step, mut end) = (
            word.width + if word.hard { word.space } else { 0. },
            word.step,
            start + 1,
        );
        let mut best = None;
        loop {
            let dash = words[end - 1].dash;
            if self.final_pass && dash.is_some() && (used <= available || best.is_none()) {
                return (end, step, used <= available);
            }
            if used + dash.unwrap_or(0.) <= available {
                best = Some((end, step, true));
            }
            if used > available && (best.is_some() || dash.is_none()) {
                return best.unwrap_or((end, step, false));
            }
            let Some(next) = words.get(end).filter(|w| !w.hard) else {
                return best.unwrap_or((end, step, false));
            };
            used += next.space + next.width;
            step = step.max(next.step);
            end += 1;
        }
    }

    pub(super) fn wrap(
        &self,
        lines: &mut Vec<Vec<Piece>>,
        paragraphs: &mut HashMap<usize, bool>,
        wrapped: &mut HashSet<usize>,
        breaks: &HashSet<usize>,
        regions: &[Region],
    ) -> Result<Vec<Slot>, String> {
        let mut words = vec![];
        let mut pieces = vec![];
        for (i, line) in std::mem::take(lines).into_iter().enumerate() {
            let first = pieces.len();
            pieces.extend(line);
            let mut a = first;
            for b in (first + 1..pieces.len())
                .filter(|k| breaks.contains(k))
                .chain(std::iter::once(pieces.len()))
            {
                let group = &pieces[a..b];
                let space = group.first().map_or(0., |r| r.gap);
                words.push(Word {
                    end: b,
                    width: group.iter().map(|r| r.gap + r.width).sum::<f64>() - space,
                    space,
                    step: self.grid.unwrap_or_else(|| {
                        group
                            .iter()
                            .map(|r| r.step)
                            .reduce(f64::max)
                            .unwrap_or(self.default_step)
                    }),
                    hard: a == first,
                    dash: group.last().and_then(|p| p.dash.map(|(_, w)| w)),
                    base: if a == first {
                        paragraphs.get(&i).copied()
                    } else {
                        None
                    },
                });
                a = b;
            }
        }
        let plan = if self.balance {
            let width = regions[0].width;
            if self.exclusion.is_some()
                || !width.is_finite()
                || regions.iter().any(|r| (r.width - width).abs() > 1e-8)
            {
                return Err(
                    "Balanced text requires equal finite widths without wrap-around".into(),
                );
            }
            Some(self.balanced(&words, width)?)
        } else {
            None
        };
        let row = |i: usize, width| {
            plan.as_ref()
                .map_or_else(|| self.row(&words, i, width), |p| p[i])
        };
        paragraphs.clear();
        let mut slots = vec![];
        let mut pieces = pieces.into_iter();
        let mut start = 0;
        let mut skipped = 0;
        let repeat = self.exclusion.is_some() && self.paginate;
        for owner in 0.. {
            let Some(region) = regions.get(if repeat { owner % self.columns } else { owner })
            else {
                break;
            };
            let mut pos = start;
            let mut used = 0.;
            let mut rows = vec![];
            let shape = self.exclusion.filter(|_| owner < self.columns);
            while pos < words.len() {
                let y = used
                    + if !rows.is_empty() && words[pos].base.is_some() {
                        self.paragraph_gap
                    } else {
                        0.
                    };
                // Grow the sampled band monotonically when a taller span enters
                // the line. A narrower interval can then move that span onward.
                let mut sample = words[pos].step;
                let (end, step, fits, x, width) = loop {
                    let (x, width) = if let Some(shape) = shape {
                        let col = if self.rtl {
                            self.columns - 1 - owner
                        } else {
                            owner
                        };
                        shape.interval(
                            col as f64 * (region.width + self.gutter),
                            region.width,
                            y,
                            sample,
                        )
                    } else {
                        (0., region.width)
                    };
                    let (end, step, fits) = row(pos, width);
                    if shape.is_none() || step <= sample {
                        break (end, step, fits, x, width);
                    }
                    sample = step;
                };
                if y + step > region.height + 1e-9 {
                    if rows.is_empty() && self.exclusion.is_none() {
                        return Err("Linked frame is shorter than one styled line".into());
                    }
                    break;
                }
                if self.exclusion.is_some() && !fits {
                    if width >= region.width - 1e-9 {
                        return Err("Word wider than the styled column".into());
                    }
                    skipped += 1;
                    if skipped > 50000 || words[pos].step <= 0. {
                        return Err("Excessive blocked lines".into());
                    }
                    used += words[pos].step;
                    continue;
                }
                rows.push((pos, end, Slot { owner, x, y, width }));
                used = y + step;
                pos = end;
            }
            if pos < words.len() && words[pos].base.is_none() && !rows.is_empty() {
                // Like plain linked frames, count widow lines at the outgoing width.
                let [orphans, mut need] = region.limits;
                while need > 0 && pos < words.len() && words[pos].base.is_none() {
                    pos = row(pos, region.width).0;
                    need -= 1;
                }
                let first = rows
                    .iter()
                    .rposition(|&(a, _, _)| words[a].base.is_some())
                    .unwrap_or(0);
                let keep = (rows.len() - first).saturating_sub(need);
                rows.truncate(first + if keep >= orphans { keep } else { 0 });
            }
            if repeat && owner >= self.columns && rows.is_empty() {
                return Err("Line height or paragraph minima prevent pagination".into());
            }
            for (a, b, slot) in rows {
                if let Some(base) = words[a].base {
                    paragraphs.insert(lines.len(), base);
                }
                if b < words.len() && !words[b].hard {
                    wrapped.insert(lines.len());
                }
                let before = if a == 0 { 0 } else { words[a - 1].end };
                let mut line: Vec<_> = pieces.by_ref().take(words[b - 1].end - before).collect();
                if !words[a].hard {
                    line[0].gap = 0.;
                }
                lines.push(line);
                slots.push(slot);
                start = b;
            }
            if start == words.len() {
                break;
            }
        }
        if start != words.len() {
            return Err("Styled text exceeds its wrap frame".into());
        }
        Ok(slots)
    }
}
