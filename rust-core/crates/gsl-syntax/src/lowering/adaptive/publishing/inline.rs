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

impl Composer {
    pub(super) fn inline(&mut self, n: &mut NodeAst) -> Result<(), String> {
        let [w, h] = dimensions(n)?;
        let value = |key| composition::nonnegative(get(&n.props, key).unwrap_or("0mm"));
        let indent = value("first-line-indent")?;
        let mut paragraph_gap = value("paragraph-gap")?;
        let grid = get(&n.props, "baseline-grid")
            .map(composition::nonnegative)
            .transpose()?;
        if indent > 0. && indent >= w {
            return Err("First-line indent must fit the frame".into());
        }
        let mut lines: Vec<Vec<Piece>> = vec![Vec::new()];
        let mut word_start = 0;
        let (mut used, mut space) = (0., 0.);
        let mut pending = String::new();
        let mut story = String::new();
        let mut wrapped = std::collections::HashSet::new();
        let mut index = 0;
        let mut runs = vec![];
        for (span_id, span) in std::mem::take(&mut n.children).into_iter().enumerate() {
            if span.kind != "span" || span.id.is_empty() || !span.children.is_empty() {
                return Err("Expected named text spans".into());
            }
            super::super::validate_language(&span)?;
            let direction = get(&span.props, "direction").unwrap_or("auto").to_owned();
            if !matches!(direction.as_str(), "auto" | "rtl" | "ltr") {
                return Err("Invalid span direction".into());
            }
            let mut run = fragment(n, span.id);
            for p in span.props {
                set(&mut run.props, &p.key, p.value)
            }
            let (size, step) = metrics(&run)?;
            let text = transformed(&run);
            story.push_str(&text);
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
        let mut outgoing = None;
        let mut dy = 0.;
        for (span_id, direction, run, size, step, limit) in runs {
            let end = *graphemes.range(limit..).next().unwrap();
            let mut rest = &story[offset..end];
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
                    used = 0.;
                    space = 0.;
                    word_start = 0;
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
                    let whole = format!("{prefix}{}{suffix}", &story[left..right]);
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
                        if let (Some(previous), Some(entry)) =
                            (outgoing, measured.anchors[rtl as usize])
                        {
                            let correction: f64 = previous - entry;
                            if correction.abs() <= size * 0.16 {
                                dy = correction;
                            }
                        }
                    }
                    if offset == right && joins.contains(&right) {
                        outgoing = measured.anchors[(!rtl) as usize].map(|exit| exit + dy);
                    }
                    let x = if rtl { full - edges[1] } else { edges[0] };
                    context = Some((whole, x.max(0.), full, rtl));
                    (edges[1] - edges[0]).max(0.)
                } else {
                    self.layout(&run, word, 0.)?.width
                };
                if space > 0. || breaks.contains(&start) {
                    word_start = lines.last().unwrap().len();
                }
                let inset = if paragraph_lines.last().unwrap().0 == lines.len() - 1 {
                    indent
                } else {
                    0.
                };
                if w > 0. && word_start > 0 && used + space + width > w - inset {
                    // Carry all adjacent styled fragments of the unbroken word.
                    wrapped.insert(lines.len() - 1);
                    let mut carry = lines.last_mut().unwrap().split_off(word_start);
                    if let Some(first) = carry.first_mut() {
                        first.gap = 0.;
                    }
                    used = carry.iter().map(|p| p.width).sum();
                    lines.push(carry);
                    word_start = 0;
                    space = 0.;
                }
                if index >= 50000 {
                    return Err("Too many inline fragments".into());
                }
                let mut part = fragment(&run, format!("{}__{index}", run.id));
                index += 1;
                part.props.retain(|p| p.key != "text-transform");
                pending.push_str(word);
                set(&mut part.props, "@reading", std::mem::take(&mut pending));
                set(&mut part.props, "@composed-run", "true".into());
                set(&mut part.props, "content", format!("\"{word}\""));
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
                    span: span_id,
                    direction: direction.clone(),
                    gap: space,
                    dy,
                    width,
                    size,
                    step,
                });
                used += space + width;
                space = 0.;
            }
        }
        let direction = get(&n.props, "direction").unwrap_or("auto");
        let mut paragraphs = HashMap::new();
        for (i, &(line, start)) in paragraph_lines.iter().enumerate() {
            let end = paragraph_lines.get(i + 1).map_or(story.len(), |p| p.1);
            paragraphs.insert(line, crate::is_rtl(direction, &story[start..end]));
        }
        let mut rtl = paragraphs[&0];
        let mut paragraph_start = None;
        let mut y = 0.;
        let justify = get(&n.props, "text-align") == Some("justify");
        for (i, mut line) in lines.into_iter().enumerate() {
            if let Some(&base) = paragraphs.get(&i) {
                if i > 0 {
                    y += paragraph_gap;
                }
                rtl = base;
                paragraph_start = Some(if rtl { "rtl" } else { "ltr" });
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
                0.
            };
            let max = if grid.is_some() {
                largest
            } else {
                line.iter().map(|r| r.size).fold(0., f64::max)
            };
            let height = line
                .iter()
                .map(|r| r.step)
                .reduce(f64::max)
                .unwrap_or(metrics(n)?.1);
            let spare = (w - inset - line.iter().map(|r| r.gap + r.width).sum::<f64>()).max(0.);
            let gaps = line.iter().skip(1).filter(|r| r.gap > 0.).count();
            let shift = if justify && wrapped.contains(&i) && gaps > 0 {
                for part in line.iter_mut().skip(1).filter(|r| r.gap > 0.) {
                    part.gap += spare / gaps as f64;
                }
                0.
            } else {
                spare * align
            };
            let shift = shift + if rtl { 0. } else { inset };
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
                        x + shift,
                        y + (max - part.size) * 0.85 + part.dy
                    ),
                );
                n.children.push(part.node);
            }
            y += grid.unwrap_or(height);
        }
        if let Some(last) = n.children.last_mut() {
            let text = format!(
                "{}{pending}",
                get(&last.props, "@reading").unwrap_or_default()
            );
            set(&mut last.props, "@reading", text);
        }
        check_height(n, h, y)?;
        n.props.retain(|p| {
            !matches!(
                p.key.as_str(),
                "text-align" | "paragraph-gap" | "first-line-indent" | "baseline-grid"
            )
        });
        set(
            &mut n.props,
            "@inline",
            if paragraphs[&0] { "rtl" } else { "ltr" }.into(),
        );
        finish_group(n, w, h, y);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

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
