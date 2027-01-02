//! Keep fragments in source order and assign their visual coordinates separately.
use super::*;
use unicode_bidi::{BidiInfo, Level};

struct Piece {
    node: NodeAst,
    span: usize,
    direction: String,
    gap: f64,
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
        let mut lines: Vec<Vec<Piece>> = vec![Vec::new()];
        let mut word_start = 0;
        let (mut used, mut space) = (0., 0.);
        let mut pending = String::new();
        let mut story = String::new();
        let mut wrapped = std::collections::HashSet::new();
        let mut index = 0;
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
            let mut rest = text.as_str();
            let breakable =
                |c: char| c.is_whitespace() && !matches!(c, '\u{a0}' | '\u{202f}' | '\u{2007}');
            while let Some(c) = rest.chars().next() {
                if c == '\n' {
                    lines.push(vec![]);
                    used = 0.;
                    space = 0.;
                    word_start = 0;
                    pending.push(c);
                    rest = &rest[1..];
                    continue;
                }
                let end = rest
                    .find(|v| v == '\n' || breakable(v) != breakable(c))
                    .unwrap_or(rest.len());
                let word = &rest[..end];
                rest = &rest[end..];
                let width = self.layout(&run, word, 0.)?.width;
                if breakable(c) {
                    space += width;
                    pending.push_str(word);
                    continue;
                }
                if space > 0. {
                    word_start = lines.last().unwrap().len();
                }
                if w > 0. && word_start > 0 && used + space + width > w {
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
                let dir = if crate::is_rtl(&direction, word) {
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
                    width,
                    size,
                    step,
                });
                used += space + width;
                space = 0.;
            }
        }
        let rtl = crate::is_rtl(get(&n.props, "direction").unwrap_or("auto"), &story);
        let align = match get(&n.props, "text-align").unwrap_or("start") {
            "center" => 0.5,
            "right" => 1.,
            "start" | "justify" if rtl => 1.,
            "end" if !rtl => 1.,
            _ => 0.,
        };
        let mut y = 0.;
        let justify = get(&n.props, "text-align") == Some("justify");
        for (i, mut line) in lines.into_iter().enumerate() {
            let max = line.iter().map(|r| r.size).fold(0., f64::max);
            let height = line
                .iter()
                .map(|r| r.step)
                .reduce(f64::max)
                .unwrap_or(metrics(n)?.1);
            let spare = (w - line.iter().map(|r| r.gap + r.width).sum::<f64>()).max(0.);
            let gaps = line.iter().skip(1).filter(|r| r.gap > 0.).count();
            let shift = if justify && wrapped.contains(&i) && gaps > 0 {
                for part in line.iter_mut().skip(1).filter(|r| r.gap > 0.) {
                    part.gap += spare / gaps as f64;
                }
                0.
            } else {
                spare * align
            };
            let xs = positions(&line, rtl);
            for (mut part, x) in line.into_iter().zip(xs) {
                set(
                    &mut part.node.props,
                    "at",
                    format!("{}mm {}mm", x + shift, y + (max - part.size) * 0.85),
                );
                n.children.push(part.node);
            }
            y += height;
        }
        if let Some(last) = n.children.last_mut() {
            let text = format!(
                "{}{pending}",
                get(&last.props, "@reading").unwrap_or_default()
            );
            set(&mut last.props, "@reading", text);
        }
        check_height(n, h, y)?;
        n.props.retain(|p| p.key != "text-align");
        set(
            &mut n.props,
            "@inline",
            if rtl { "rtl" } else { "ltr" }.into(),
        );
        finish_group(n, w, h, y);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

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
