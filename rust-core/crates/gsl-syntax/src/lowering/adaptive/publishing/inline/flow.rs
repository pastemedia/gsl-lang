//! Keep shaping and logical order stable while rewrapping at each frame width.
use super::{HashMap, HashSet, Piece};

pub(super) struct Region {
    pub width: f64,
    pub height: f64,
    pub limits: [usize; 2],
}
pub(super) struct Flow {
    pub indent: f64,
    pub hanging: f64,
    pub grid: Option<f64>,
    pub paragraph_gap: f64,
    pub default_step: f64,
    pub final_pass: bool,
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
impl Flow {
    fn row(&self, words: &[Word], start: usize, width: f64) -> (usize, f64) {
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
                return (end, step);
            }
            if used + dash.unwrap_or(0.) <= available {
                best = Some((end, step));
            }
            if used > available && (best.is_some() || dash.is_none()) {
                return best.unwrap_or((end, step));
            }
            let Some(next) = words.get(end).filter(|w| !w.hard) else {
                return best.unwrap_or((end, step));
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
    ) -> Result<Vec<usize>, String> {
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
        paragraphs.clear();
        let mut owners = vec![];
        let mut pieces = pieces.into_iter();
        let mut start = 0;
        for (owner, region) in regions.iter().enumerate() {
            let mut pos = start;
            let mut used = 0.;
            let mut rows = vec![];
            while pos < words.len() {
                let (end, step) = self.row(&words, pos, region.width);
                used += step;
                if !rows.is_empty() && words[pos].base.is_some() {
                    used += self.paragraph_gap;
                }
                if used > region.height + 1e-9 {
                    if rows.is_empty() {
                        return Err("Linked frame is shorter than one styled line".into());
                    }
                    break;
                }
                rows.push((pos, end));
                pos = end;
            }
            if pos < words.len() && words[pos].base.is_none() && !rows.is_empty() {
                // Like plain linked frames, count widow lines at the outgoing width.
                let [orphans, mut need] = region.limits;
                while need > 0 && pos < words.len() && words[pos].base.is_none() {
                    pos = self.row(&words, pos, region.width).0;
                    need -= 1;
                }
                let first = rows
                    .iter()
                    .rposition(|&(a, _)| words[a].base.is_some())
                    .unwrap_or(0);
                let keep = (rows.len() - first).saturating_sub(need);
                rows.truncate(first + if keep >= orphans { keep } else { 0 });
            }
            for (a, b) in rows {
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
                owners.push(owner);
                start = b;
            }
        }
        Ok(owners)
    }
}
