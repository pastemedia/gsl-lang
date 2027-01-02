//! Keep fragments in source order and assign their visual coordinates separately.
use super::*;
use std::collections::BTreeSet;
use std::ops::Bound::{Excluded, Unbounded};
use unicode_bidi::{BidiInfo, Level};
use unicode_segmentation::UnicodeSegmentation;

fn is_space(c: char) -> bool {
    c.is_whitespace() && !matches!(c, '\u{a0}' | '\u{202f}' | '\u{2007}')
}

// Use a zero-width joiner only when the actual neighbours would join.
// A font boundary must not stitch two incompatible ligature outlines together.
fn joining(story: &str, at: usize) -> bool {
    use icu_properties::{props::JoiningType as J, CodePointMapData};
    let types = CodePointMapData::<J>::new();
    let visible = |c| {
        let kind = types.get(c);
        (kind != J::Transparent).then_some(kind)
    };
    matches!(
        story[..at].chars().rev().find_map(visible),
        Some(J::DualJoining | J::LeftJoining | J::JoinCausing)
    ) && matches!(
        story[at..].chars().find_map(visible),
        Some(J::DualJoining | J::RightJoining | J::JoinCausing)
    )
}

// One discretionary tatweel at an existing Arabic join. Keep combining
// marks attached and leave lam-alef ligatures and explicit controls alone.
fn elongate(word: &str) -> Option<String> {
    if word.contains(['ـ', '\u{200c}', '\u{200d}']) {
        return None;
    }
    let mut prev = ' ';
    let mut best = None;
    for (i, cluster) in word.grapheme_indices(true) {
        let next = cluster.chars().next()?;
        if ('ء'..='ي').contains(&prev)
            && ('ء'..='ي').contains(&next)
            && !(prev == 'ل' && "اأإآ".contains(next))
            && joining(word, i)
        {
            best = Some(i);
            if "سشصض".contains(prev) {
                break;
            }
        }
        prev = next;
    }
    let mut display = word.to_owned();
    display.insert(best?, 'ـ');
    Some(display)
}

fn boundaries(story: &str) -> BTreeSet<usize> {
    let mut cuts: BTreeSet<_> = unicode_linebreak::linebreaks(story)
        .map(|(pos, _)| pos)
        .collect();
    cuts.insert(0);
    for (i, c) in story.char_indices() {
        if is_space(c) {
            cuts.insert(i);
            cuts.insert(i + c.len_utf8());
        }
    }
    cuts
}

struct Piece {
    node: NodeAst,
    span: usize,
    direction: String,
    gap: f64,
    dy: f64,
    width: f64,
    size: f64,
    step: f64,
    dash: Option<(usize, f64)>,
}

// Resolve the whole line, including spaces and directional isolates. Synthetic
// controls are only for layout and never enter the document's reading text.
fn positions(line: &[Piece], rtl: bool) -> Vec<f64> {
    let mut text = String::new();
    let mut tokens = vec![];
    let mut close = false;
    for (i, part) in line.iter().enumerate() {
        let new = i == 0 || line[i - 1].span != part.span;
        if new && close {
            text.push('\u{2069}');
        }
        if part.gap > 0. {
            tokens.push((text.len(), None, part.gap));
            text.push(' ');
        }
        if new {
            close = part.direction != "auto";
            if close {
                text.push(if part.direction == "rtl" {
                    '\u{2067}'
                } else {
                    '\u{2066}'
                });
            }
        }
        tokens.push((text.len(), Some(i), part.width));
        text.push_str(content(&part.node));
    }
    if close {
        text.push('\u{2069}');
    }
    let bidi = BidiInfo::new(&text, Some(if rtl { Level::rtl() } else { Level::ltr() }));
    let levels: Vec<_> = tokens.iter().map(|t| bidi.levels[t.0]).collect();
    let mut xs = vec![0.; line.len()];
    let mut x = 0.;
    for index in BidiInfo::reorder_visual(&levels) {
        let (_, id, width) = tokens[index];
        if let Some(id) = id {
            xs[id] = x;
        }
        x += width;
    }
    xs
}

// Prefix heights include paragraph gaps. Exclude the leading gap of each
// column and search for the smallest height that fits all legal ranges.
fn column_starts(
    steps: &[f64],
    paragraphs: &HashMap<usize, bool>,
    gap: f64,
    count: usize,
    [orphans, widows]: [usize; 2],
    page_height: Option<f64>,
) -> Vec<usize> {
    if count == 1 && page_height.is_none() {
        return vec![0];
    }
    let mut ends = vec![0.];
    let mut legal = Vec::new();
    let mut paragraph_starts = Vec::new();
    let mut first = 0usize;
    for (i, step) in steps.iter().enumerate() {
        ends.push(ends[i] + step + if paragraphs.contains_key(&i) { gap } else { 0. });
        if i + 1 == steps.len() || paragraphs.contains_key(&(i + 1)) {
            paragraph_starts.push(first);
            legal.extend(first.saturating_add(orphans)..(i + 2).saturating_sub(widows));
            legal.push(i + 1);
            first = i + 1;
        }
    }
    let pack = |height: f64| {
        let mut starts = Vec::new();
        let mut start = 0;
        let max_columns = if page_height.is_some() {
            steps.len()
        } else {
            count
        };
        for _ in 0..max_columns {
            starts.push(start);
            let limit = ends[start]
                + height
                + if paragraphs.contains_key(&start) {
                    gap
                } else {
                    0.
                };
            let cut = legal.partition_point(|&end| ends[end] <= limit + 1e-9);
            let end = *legal.get(cut.checked_sub(1)?)?;
            if end == steps.len() {
                return Some(starts);
            }
            // A middle column within one paragraph must satisfy both minima.
            let first = paragraph_starts[paragraph_starts.partition_point(|&i| i <= end) - 1];
            if end <= start || (first < start && end - start < orphans.max(widows)) {
                return None;
            }
            start = end;
        }
        None
    };
    if let Some(height) = page_height {
        return pack(height).unwrap_or_default();
    }
    let mut low = steps.iter().copied().fold(0., f64::max);
    let mut high = ends[steps.len()];
    for _ in 0..48 {
        let mid = (low + high) / 2.;
        if pack(mid).is_some() {
            high = mid;
        } else {
            low = mid;
        }
    }
    pack(high).unwrap_or_else(|| vec![0])
}

mod flow;

impl Composer {
    fn protrusion(&mut self, part: &Piece, right: bool) -> Result<f64, String> {
        let text = content(&part.node);
        let rtl = get(&part.node.props, "direction") == Some("rtl");
        let edge = if rtl == right {
            text.chars().next()
        } else {
            text.chars().next_back()
        };
        let Some(c) =
            edge.filter(|c| "“”‘’«»‹›（）()[]{}「」『』、。！，：；؟،؛.,:;!?…–—-\"'".contains(*c))
        else {
            return Ok(0.);
        };
        let advance = self.layout(&part.node, &c.to_string(), 0.)?.width;
        Ok((advance * 0.5).min(part.size * 0.35).min(part.width * 0.5))
    }

    pub(super) fn inline(
        &mut self,
        n: &mut NodeAst,
        targets: &mut [&mut NodeAst],
    ) -> Result<(), String> {
        let shape = self.exclusions.remove(&n.id);
        self.layout_inline(n, targets, None, shape.as_ref())
    }

    fn layout_inline(
        &mut self,
        n: &mut NodeAst,
        targets: &mut [&mut NodeAst],
        selected: Option<BTreeSet<usize>>,
        shape: Option<&composition::Exclusion>,
    ) -> Result<(), String> {
        let [frame_width, h] = dimensions(n)?;
        let count = get(&n.props, "columns")
            .unwrap_or("1")
            .parse::<usize>()
            .ok()
            .filter(|n| (1..=8).contains(n))
            .ok_or("Expected 1 to 8 columns")?;
        let gutter = composition::nonnegative(get(&n.props, "column-gap").unwrap_or("4mm"))?;
        let w = (frame_width - gutter * (count - 1) as f64) / count as f64;
        if count > 1 && w <= 0. {
            return Err("Invalid column width or gap".into());
        }
        let paginate = get(&n.props, "paginate") == Some("true");
        if paginate && (w <= 0. || h <= 0.) {
            return Err("Pagination requires a fixed text frame".into());
        }
        if count == 1
            && !paginate
            && targets.is_empty()
            && ["widows", "orphans"]
                .iter()
                .any(|k| get(&n.props, k).is_some())
        {
            return Err("Styled paragraph limits require multiple columns".into());
        }
        let limits = minima(n)?;
        let value = |key| composition::nonnegative(get(&n.props, key).unwrap_or("0mm"));
        let indent = value("first-line-indent")?;
        let hanging = value("hanging-indent")?;
        let mut paragraph_gap = value("paragraph-gap")?;
        let grid = get(&n.props, "baseline-grid")
            .map(composition::nonnegative)
            .transpose()?;
        if indent.max(hanging) > 0. && indent.max(hanging) >= w {
            return Err("Paragraph indents must fit the frame".into());
        }
        let mut lines: Vec<Vec<Piece>> = vec![Vec::new()];
        let mut word_breaks = HashSet::new();
        let mut space = 0.;
        let mut pending = String::new();
        let mut story = String::new();
        let mut wrapped = std::collections::HashSet::new();
        let mut index = 0;
        let mode = get(&n.props, "hyphens").unwrap_or("manual");
        if !matches!(mode, "manual" | "auto") {
            return Err("Expected hyphens: auto or manual".into());
        }
        let mut raw = String::new();
        let mut dictionaries = Vec::new();
        let mut runs = vec![];
        for (span_id, span) in n.children.iter().enumerate() {
            if span.kind != "span" || span.id.is_empty() || !span.children.is_empty() {
                return Err("Expected named text spans".into());
            }
            if get(&span.props, "optical-margin").is_some()
                || get(&span.props, "text-justify").is_some()
            {
                return Err("Set optical-margin and text-justify on the frame".into());
            }
            super::super::validate_language(span)?;
            let direction = get(&span.props, "direction").unwrap_or("auto").to_owned();
            if !matches!(direction.as_str(), "auto" | "rtl" | "ltr") {
                return Err("Invalid span direction".into());
            }
            let mut run = fragment(n, span.id.clone());
            for p in &span.props {
                set(&mut run.props, &p.key, p.value.clone())
            }
            apply_kerning(&mut run)?;
            let (size, step) = metrics(&run)?;
            let text = transformed(&run);
            if selected.is_none() {
                raw.push_str(&text);
                let dictionary = match get(&run.props, "hyphens").unwrap_or(mode) {
                    "auto" => Some(hyphenation::dictionary(
                        get(&run.props, "language")
                            .map(crate::string_content)
                            .unwrap_or("en-US"),
                    )?),
                    "manual" => None,
                    _ => return Err("Expected hyphens: auto or manual".into()),
                };
                dictionaries.push((raw.len(), dictionary));
            }
            story.extend(text.chars().filter(|&c| c != '\u{ad}'));
            runs.push((span_id, direction, run, size, step, story.len()));
        }
        let largest = runs.iter().map(|r| r.3).fold(metrics(n)?.0, f64::max);
        if let Some(step) = grid {
            if step <= 0. || step + 1e-9 < largest {
                return Err("Baseline interval must fit the largest span".into());
            }
            paragraph_gap = (paragraph_gap / step - 1e-9).ceil() * step;
        }
        // The style of the first scalar owns an entire grapheme, even if a
        // source boundary lands inside a combining or emoji sequence.
        let mut graphemes: BTreeSet<_> = story.grapheme_indices(true).map(|(i, _)| i).collect();
        graphemes.insert(story.len());
        let mut breaks = boundaries(&story);
        breaks.retain(|i| graphemes.contains(i));
        let final_pass = selected.is_some();
        let mut points =
            selected.unwrap_or_else(|| hyphenation::inline_points(&raw, &dictionaries));
        points.retain(|i| graphemes.contains(i) && !breaks.contains(i));
        breaks.extend(points.iter().copied());
        // Direction changes separate shaping runs but cannot trigger wrapping.
        let mut cuts = breaks.clone();
        let mut previous = None;
        for (i, c) in story.char_indices() {
            use unicode_bidi::BidiClass::{AL, AN, EN, L, R};
            if !graphemes.contains(&i) {
                continue;
            }
            if breaks.contains(&i) {
                previous = None;
            }
            let rightward = match unicode_bidi::bidi_class(c) {
                L | EN | AN => true,
                R | AL => false,
                _ => continue,
            };
            if previous
                .replace(rightward)
                .is_some_and(|prev| prev != rightward)
            {
                cuts.insert(i);
            }
        }
        let mut joins = BTreeSet::new();
        let mut previous_face = None;
        let mut start = 0;
        for (_, _, run, size, _, limit) in &runs {
            let end = *graphemes.range(*limit..).next().unwrap();
            if start == end {
                continue;
            }
            let weight = match get(&run.props, "font-weight") {
                Some("bold") => 700,
                Some(value) => value.parse::<u16>().unwrap_or(400),
                None => 400,
            };
            let face = (
                get(&run.props, "font-family")
                    .unwrap_or("Noto Sans")
                    .trim_matches('"'),
                weight,
                *size,
                get(&run.props, "font-variations"),
                get(&run.props, "font-optical-sizing"),
                get(&run.props, "font-features"),
            );
            if previous_face.replace(face) != Some(face)
                && cuts.insert(start)
                && joining(&story, start)
            {
                joins.insert(start);
            }
            start = end;
        }
        let mut offset = 0;
        let mut context_bytes = 0;
        let mut paragraph_lines = vec![(0, 0)];
        let mut outgoing = vec![];
        let mut dy = 0.;
        for (span_id, direction, run, size, step, limit) in runs {
            let end = *graphemes.range(limit..).next().unwrap();
            let mut rest = &story[offset..end];
            let last_visible = offset + rest.trim_end().len();
            while let Some(c) = rest.chars().next() {
                let left = *cuts.range(..=offset).next_back().unwrap();
                let right = *cuts.range((Excluded(offset), Unbounded)).next().unwrap();
                let end = (right - offset).min(rest.len());
                let start = offset;
                offset += end;
                let word = &rest[..end];
                rest = &rest[end..];
                if matches!(
                    word,
                    "\n" | "\r" | "\r\n" | "\u{85}" | "\u{2028}" | "\u{2029}"
                ) {
                    if word != "\u{2028}" {
                        paragraph_lines.push((lines.len(), offset));
                    }
                    lines.push(vec![]);
                    space = 0.;
                    pending.push_str(word);
                    continue;
                }
                if is_space(c) {
                    space += self.layout(&run, word, 0.)?.width;
                    pending.push_str(word);
                    continue;
                }
                if start == left {
                    dy = 0.;
                }
                let show_dash = final_pass && points.contains(&offset);
                let display = if show_dash {
                    format!("{word}-")
                } else {
                    word.to_owned()
                };
                let mut context = None;
                let width = if left < start
                    || right > offset
                    || joins.contains(&left)
                    || joins.contains(&right)
                {
                    let prefix = if joins.contains(&left) {
                        "\u{200d}"
                    } else {
                        ""
                    };
                    let suffix = if joins.contains(&right) {
                        "\u{200d}"
                    } else {
                        ""
                    };
                    let mut whole = format!("{prefix}{}{suffix}", &story[left..right]);
                    if final_pass && points.contains(&right) {
                        whole.push('-');
                    }
                    context_bytes += whole.len();
                    if whole.len() > 8192 || context_bytes > 4_000_000 {
                        return Err("Inline shaping context exceeds limit".into());
                    }
                    let mut edges = [0.; 2];
                    let rtl = crate::is_rtl(&direction, &whole);
                    let mut style = run.clone();
                    set(
                        &mut style.props,
                        "direction",
                        if rtl { "rtl" } else { "ltr" }.into(),
                    );
                    // A joiner can share its neighbour's glyph cluster.
                    let first = if start == left {
                        0
                    } else {
                        start - left + prefix.len()
                    };
                    let last = if offset == right {
                        whole.len()
                    } else {
                        offset - left + prefix.len()
                    };
                    let measured =
                        self.measure_range(&style, &whole, 0., Some((&(first..last), &mut edges)))?;
                    let full = measured.width;
                    if start == left && joins.contains(&left) {
                        dy = cursive::join_shift(&outgoing, &measured.anchors[rtl as usize], size);
                    }
                    if offset == right && joins.contains(&right) {
                        outgoing.clone_from(&measured.anchors[(!rtl) as usize]);
                        for stroke in &mut outgoing {
                            stroke.y += dy;
                        }
                    }
                    let x = if rtl { full - edges[1] } else { edges[0] };
                    context = Some((whole, x.max(0.), full, rtl));
                    (edges[1] - edges[0]).max(0.)
                } else {
                    self.layout(&run, &display, 0.)?.width
                };
                if space > 0. || breaks.contains(&start) {
                    word_breaks.insert(index);
                }
                if index >= 50000 {
                    return Err("Too many inline fragments".into());
                }
                let mut part = fragment(&run, format!("{}__{index}", run.id));
                if offset == last_visible {
                    if let Some(key) = get(&run.props, "@span-note") {
                        set(&mut part.props, "@span-note", key.to_owned());
                    }
                }
                index += 1;
                part.props.retain(|p| p.key != "text-transform");
                pending.push_str(word);
                set(&mut part.props, "@reading", std::mem::take(&mut pending));
                set(&mut part.props, "@composed-run", "true".into());
                set(&mut part.props, "content", format!("\"{display}\""));
                if show_dash {
                    set(&mut part.props, "@discretionary-hyphen", "true".into());
                }
                let dash = if points.contains(&offset) {
                    Some((
                        offset,
                        if show_dash {
                            0.
                        } else {
                            self.layout(&run, "-", 0.)?.width
                        },
                    ))
                } else {
                    None
                };
                set(&mut part.props, "text-align", "left".into());
                if let Some((whole, x, total, _)) = &context {
                    set(&mut part.props, "@shape-text", whole.clone());
                    set(&mut part.props, "@shape-offset", x.to_string());
                    set(&mut part.props, "@shape-width", total.to_string());
                }
                let dir = if context
                    .map(|c| c.3)
                    .unwrap_or_else(|| crate::is_rtl(&direction, word))
                {
                    "rtl"
                } else {
                    "ltr"
                };
                set(&mut part.props, "direction", dir.into());
                resize(&mut part, width, step);
                lines.last_mut().unwrap().push(Piece {
                    node: part,
                    dash,
                    span: span_id,
                    direction: direction.clone(),
                    gap: space,
                    dy,
                    width,
                    size,
                    step,
                });
                space = 0.;
            }
        }
        let direction = get(&n.props, "direction").unwrap_or("auto");
        let mut paragraphs = HashMap::new();
        for (i, &(line, start)) in paragraph_lines.iter().enumerate() {
            let end = paragraph_lines.get(i + 1).map_or(story.len(), |p| p.1);
            paragraphs.insert(line, crate::is_rtl(direction, &story[start..end]));
        }
        let default_step = metrics(n)?.1;
        let mut regions = vec![];
        if targets.is_empty() && shape.is_none() {
            regions.push(flow::Region {
                width: if w > 0. { w } else { f64::INFINITY },
                height: f64::INFINITY,
                limits,
            });
        } else {
            if w <= 0. || h <= 0. {
                return Err("Invalid styled frame dimensions".into());
            }
            for _ in 0..count {
                regions.push(flow::Region {
                    width: w,
                    height: h,
                    limits,
                });
            }
            for (i, target) in targets.iter().enumerate() {
                let [width, height] = dimensions(target)?;
                let last = i + 1 == targets.len();
                if width <= indent.max(hanging) || (!last && height <= 0.) {
                    return Err(
                        "Linked frame must fit the story indents and have positive dimensions"
                            .into(),
                    );
                }
                regions.push(flow::Region {
                    width,
                    height: if last { f64::INFINITY } else { height },
                    limits: minima(target)?,
                });
            }
        }
        let flow = flow::Flow {
            exclusion: shape,
            columns: count,
            rtl: paragraphs[&0],
            gutter,
            paginate,
            final_pass,
            balance: get(&n.props, "text-wrap") == Some("balance"),
            indent,
            hanging,
            grid,
            paragraph_gap,
            default_step,
        };
        let slots = flow.wrap(
            &mut lines,
            &mut paragraphs,
            &mut wrapped,
            &word_breaks,
            &regions,
        )?;
        if !final_pass && !points.is_empty() {
            // Reshape with only the selected cuts, preserving ligatures and
            // contextual forms everywhere a suggestion was not used.
            let chosen = wrapped
                .iter()
                .filter_map(|&i| lines[i].last()?.dash.map(|(pos, _)| pos))
                .collect();
            drop(lines);
            return self.layout_inline(n, targets, Some(chosen), shape);
        }
        n.children.clear();
        let steps: Vec<_> = lines
            .iter()
            .map(|line| {
                grid.unwrap_or_else(|| {
                    line.iter()
                        .map(|r| r.step)
                        .reduce(f64::max)
                        .unwrap_or(default_step)
                })
            })
            .collect();
        let starts = if targets.is_empty() && shape.is_none() {
            column_starts(
                &steps,
                &paragraphs,
                paragraph_gap,
                count,
                limits,
                paginate.then_some(h),
            )
        } else {
            (0..slots.len())
                .filter(|&i| i == 0 || slots[i].owner != slots[i - 1].owner)
                .collect()
        };
        if starts.is_empty() {
            return Err("Line height or paragraph minima prevent pagination".into());
        }
        let mut page_ends = Vec::new();
        let mut heights = vec![0_f64; targets.len() + 1];
        let mut destination = 0;
        let mut measure = w;
        let mut offset_x = 0.;
        let mut rtl = paragraphs[&0];
        let mut paragraph_start = None;
        let mut y = 0.;
        let justify = get(&n.props, "text-align") == Some("justify");
        let optical = get(&n.props, "optical-margin") == Some("auto");
        let kashida = get(&n.props, "text-justify") == Some("kashida");
        if (optical || kashida) && w <= 0. {
            return Err("Specify a width for optical margins and kashida".into());
        }
        for (i, mut line) in lines.into_iter().enumerate() {
            let new_column = starts.binary_search(&i);
            if let Ok(column) = new_column {
                y = 0.;
                let column = if targets.is_empty() && shape.is_none() {
                    column % count
                } else {
                    let owner = slots[i].owner;
                    destination = if targets.is_empty() {
                        0
                    } else {
                        (owner + 1).saturating_sub(count)
                    };
                    measure = slots[i].width;
                    if destination > 0 {
                        paragraph_start = Some(if rtl { "rtl" } else { "ltr" });
                    }
                    owner % count
                };
                let page_break = if shape.is_some() {
                    slots[i].owner / count > page_ends.len()
                } else {
                    i > 0 && column == 0
                };
                if paginate && page_break {
                    page_ends.push(n.children.len());
                    paragraph_start = Some(if rtl { "rtl" } else { "ltr" });
                }
                let physical = if paragraphs[&0] {
                    count - 1 - column
                } else {
                    column
                };
                offset_x = if destination == 0 {
                    physical as f64 * (w + gutter)
                } else {
                    0.
                };
            }
            if let Some(&base) = paragraphs.get(&i) {
                if new_column.is_err() {
                    y += paragraph_gap;
                }
                rtl = base;
                paragraph_start = Some(if rtl { "rtl" } else { "ltr" });
            }
            let mut line_x = 0.;
            if shape.is_some() {
                line_x = slots[i].x;
                y = slots[i].y;
                measure = slots[i].width;
            }
            let align = match get(&n.props, "text-align").unwrap_or("start") {
                "center" => 0.5,
                "right" => 1.,
                "start" | "justify" if rtl => 1.,
                "end" if !rtl => 1.,
                _ => 0.,
            };
            let inset = if paragraphs.contains_key(&i) {
                indent
            } else {
                hanging
            };
            let max = if grid.is_some() {
                largest
            } else {
                line.iter().map(|r| r.size).fold(0., f64::max)
            };
            let extent = line.iter().map(|r| r.gap + r.width).sum::<f64>();
            let (left, right) = if optical && !line.is_empty() {
                let xs = positions(&line, rtl);
                let mut margins = [0.; 2];
                for (part, x) in line.iter().zip(xs) {
                    if x < 1e-8 {
                        margins[0] = self.protrusion(part, false)?;
                    }
                    if (x + part.width - extent).abs() < 1e-8 {
                        margins[1] = self.protrusion(part, true)?;
                    }
                }
                (margins[0], margins[1])
            } else {
                (0., 0.)
            };
            let mut spare = (measure + left + right - inset - extent).max(0.);
            let gaps = line.iter().skip(1).filter(|r| r.gap > 0.).count();
            let shift = if justify && wrapped.contains(&i) && gaps > 0 {
                if kashida {
                    for part in &mut line {
                        if get(&part.node.props, "@shape-text").is_some() || part.dash.is_some() {
                            continue;
                        }
                        if let Some(display) = elongate(content(&part.node)) {
                            let layout = self.layout(&part.node, &display, 0.)?;
                            let extra = layout.width - part.width;
                            if layout.missing_glyphs == 0 && extra > 0. && extra <= spare {
                                spare -= extra;
                                part.width = layout.width;
                                resize(&mut part.node, part.width, part.step);
                                set(&mut part.node.props, "@elongated", display);
                            }
                        }
                    }
                }
                for part in line.iter_mut().skip(1).filter(|r| r.gap > 0.) {
                    part.gap += spare / gaps as f64;
                }
                0.
            } else {
                spare * align
            };
            let shift = shift - left + if rtl { 0. } else { inset };
            let xs = positions(&line, rtl);
            for (mut part, x) in line.into_iter().zip(xs) {
                if let Some(base) = paragraph_start.take() {
                    set(&mut part.node.props, "@paragraph-direction", base.into());
                }
                set(
                    &mut part.node.props,
                    "at",
                    format!(
                        "{}mm {}mm",
                        offset_x + line_x + x + shift,
                        y + (max - part.size) * 0.85 + part.dy
                    ),
                );
                if destination == 0 {
                    n.children.push(part.node);
                } else {
                    targets[destination - 1].children.push(part.node);
                }
            }
            y += steps[i];
            heights[destination] = heights[destination].max(y);
        }
        if let Some(last) = targets
            .iter_mut()
            .rev()
            .find_map(|t| t.children.last_mut())
            .or_else(|| n.children.last_mut())
        {
            let text = format!(
                "{}{pending}",
                get(&last.props, "@reading").unwrap_or_default()
            );
            set(&mut last.props, "@reading", text);
        }
        if paginate {
            page_ends.push(n.children.len());
            self.inline_breaks.insert(n.id.clone(), page_ends);
        }
        let used_height = heights[0];
        check_height(n, h, used_height)?;
        for (target, height) in targets.iter_mut().zip(&heights[1..]) {
            let [tw, th] = dimensions(target)?;
            check_height(target, th, *height)?;
            set(
                &mut target.props,
                "@inline",
                if paragraphs[&0] { "rtl" } else { "ltr" }.into(),
            );
            finish_group(target, tw, th, *height);
        }
        n.props.retain(|p| {
            !matches!(
                p.key.as_str(),
                "text-align"
                    | "text-wrap"
                    | "optical-margin"
                    | "text-justify"
                    | "paragraph-gap"
                    | "hanging-indent"
                    | "first-line-indent"
                    | "baseline-grid"
                    | "hyphens"
                    | "wrap-around"
                    | "wrap-gap"
            )
        });
        set(
            &mut n.props,
            "@inline",
            if paragraphs[&0] { "rtl" } else { "ltr" }.into(),
        );
        finish_group(n, frame_width, h, used_height);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn balanced_columns_respect_paragraph_limits_and_heights() {
        let one = HashMap::from([(0, false)]);
        assert_eq!(column_starts(&[1.; 5], &one, 0., 2, [2, 3], None), [0, 2]);
        assert_eq!(column_starts(&[1.; 5], &one, 0., 2, [3, 3], None), [0]);
        assert_eq!(
            column_starts(&[1.; 7], &one, 0., 3, [2, 2], None),
            [0, 3, 5]
        );
        assert_eq!(
            column_starts(&[6., 2., 2., 2.], &one, 0., 2, [1, 1], None),
            [0, 1]
        );
        let two = HashMap::from([(0, true), (2, false)]);
        assert_eq!(column_starts(&[1.; 5], &two, 9., 2, [2, 2], None), [0, 2]);
    }

    #[test]
    fn elongation_preserves_marks_ligatures_and_join_controls() {
        assert_eq!(elongate("سَلام").as_deref(), Some("سَـلام"));
        for word in ["لا", "لأ", "اب", "سـم", "س\u{200c}م", "س\u{200d}م", "office"] {
            assert_eq!(elongate(word), None);
        }
    }

    #[test]
    fn joining_respects_marks_and_non_joiners() {
        assert!(joining("مَرحبا", "مَ".len()));
        assert!(!joining("اب", "ا".len()));
        assert!(!joining("ب\u{200c}ت", "ب\u{200c}".len()));
        assert!(!joining("office", 2));
    }

    #[test]
    fn justified_rtl_keeps_logical_text() {
        let doc = crate::parse_document(
            r#"@version 0.8; document d {page p {
            text label {size:62mm 60mm; text-align:justify;direction:rtl;
                language:"ar";font-family:"DejaVu Sans";
                span s {content:"مرحبا بكم في رحلة ";}
                span t {content:"Flight 203";language:"en";direction:ltr;}
                span u {content:" إلى القاهرة اليوم عند الساعة العاشرة صباحا.";}
            }
        }}"#,
        )
        .unwrap();
        let runs = &doc.pages[0].layers[0].nodes[0].children;
        let frames: Vec<_> = runs
            .iter()
            .map(|n| pair(&n.props, "at").unwrap().unwrap())
            .collect();
        assert!(frames.last().unwrap()[1] > 0.);
        assert!(frames.iter().any(|[x, y]| x.abs() < 1e-6 && *y == 0.));
        assert!((frames[0][0] + dimensions(&runs[0]).unwrap()[0] - 62.).abs() < 1e-6);
        let story: String = runs
            .iter()
            .map(|n| get(&n.props, "@reading").unwrap())
            .collect();
        assert_eq!(
            story,
            "مرحبا بكم في رحلة Flight 203 إلى القاهرة اليوم عند الساعة العاشرة صباحا."
        );
    }
}
