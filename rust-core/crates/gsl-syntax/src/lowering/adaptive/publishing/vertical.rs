//! Upright CJK grid. A ruby base and its reading are one break unit.
use super::*;
use unicode_segmentation::UnicodeSegmentation;

struct Unit {
    run: usize,
    base: Vec<String>,
    reading: Vec<String>,
}

impl Unit {
    fn height(&self, em: f64) -> f64 {
        (2 * self.base.len()).max(self.reading.len()) as f64 * em / 2.
    }
    fn newline(&self) -> bool {
        matches!(self.base[0].as_str(), "\n" | "\r\n" | "\u{2028}")
    }
    fn can_follow(&self, previous: &Self) -> bool {
        !"」』）］】〉》〕。、！？：；ーぁぃぅぇぉっゃゅょァィゥェォッャュョ"
            .contains(self.base[0].chars().next().unwrap())
            && !"「『（［【〈《〔".contains(previous.base.last().unwrap().chars().next().unwrap())
    }
}

fn incompatible(n: &NodeAst) -> bool {
    n.props.iter().any(|p| {
        matches!(
            p.key.as_str(),
            "columns"
                | "paginate"
                | "next-frame"
                | "wrap-around"
                | "wrap-gap"
                | "footnote"
                | "endnote"
                | "href"
                | "hyphens"
                | "baseline-grid"
                | "paragraph-gap"
                | "first-line-indent"
                | "hanging-indent"
                | "letter-spacing"
                | "text-justify"
                | "text-wrap"
                | "optical-margin"
        )
    }) || !matches!(get(&n.props, "direction"), None | Some("auto" | "ltr"))
}

pub(super) fn compose(n: &mut NodeAst, mode: &str) -> Result<(), String> {
    let [w, h] = dimensions(n)?;
    let (em, leading) = metrics(n)?;
    if incompatible(n)
        || w <= 0.
        || h <= 0.
        || get(&n.props, "content").is_some()
        || get(&n.props, "text-align").unwrap_or("start") != "start"
    {
        return Err(
            "Use a fixed, start-aligned vertical frame without horizontal flow options".into(),
        );
    }
    let mut runs = vec![];
    let mut units = vec![];
    let mut count = 0;
    for (index, span) in n.children.iter().enumerate() {
        if span.kind != "span"
            || span.id.is_empty()
            || !span.children.is_empty()
            || incompatible(span)
        {
            return Err("Expected named upright spans".into());
        }
        super::super::validate_language(span)?;
        let mut run = fragment(n, span.id.clone());
        for p in &span.props {
            set(&mut run.props, &p.key, p.value.clone());
        }
        let text = transformed(&run);
        if text.is_empty() || (metrics(&run)?.0 - em).abs() > 1e-8 {
            return Err("Use nonempty upright spans at the frame font size".into());
        }
        apply_kerning(&mut run)?;
        run.props.retain(|p| p.key != "text-transform");
        let features = get(&run.props, "font-features")
            .unwrap_or("")
            .trim_matches('"');
        let features = format!("{features},vert=1,vrt2=1");
        set(
            &mut run.props,
            "font-features",
            format!("\"{}\"", features.trim_start_matches(',')),
        );
        let base: Vec<_> = text.graphemes(true).map(str::to_owned).collect();
        count += base.len();
        if let Some(value) = get(&span.props, "ruby") {
            let ruby = crate::string_content(value);
            if !value.starts_with('"')
                || !value.ends_with('"')
                || ruby.contains('"')
                || ruby.is_empty()
                || ruby.contains(char::is_whitespace)
                || text.contains(char::is_whitespace)
            {
                return Err("Use one quoted ruby reading and base without whitespace".into());
            }
            let reading: Vec<_> = ruby.graphemes(true).map(str::to_owned).collect();
            count += reading.len();
            units.push(Unit {
                run: index,
                base,
                reading,
            });
        } else {
            units.extend(base.into_iter().map(|g| Unit {
                run: index,
                base: vec![g],
                reading: vec![],
            }));
        }
        if count > 10000 {
            return Err("Too many vertical glyphs".into());
        }
        runs.push(run);
    }
    let width = if units.iter().any(|u| !u.reading.is_empty()) {
        1.6 * em
    } else {
        em
    };
    let step = width.max(leading);
    let mut offset = 0.;
    let mut start = 0;
    let mut children = vec![];
    let mut pending = String::new();
    let mut paragraph = true;
    while start < units.len() {
        if offset + width > w + 1e-8 {
            return Err("Vertical text exceeds frame width".into());
        }
        let x = if mode == "vertical-rl" {
            w - width - offset
        } else {
            offset
        };
        let mut end = start;
        let mut used = 0.;
        while end < units.len() && !units[end].newline() {
            used += units[end].height(em);
            if used > h + 1e-8 {
                while end > start && !units[end].can_follow(&units[end - 1]) {
                    end -= 1;
                }
                if end == start {
                    return Err("Vertical group or punctuation exceeds frame height".into());
                }
                break;
            }
            end += 1;
        }
        let mut y = 0.;
        for unit in &units[start..end] {
            let run = &runs[unit.run];
            let height = unit.height(em);
            for (role, glyphs, size, left) in [
                ("RB", &unit.base, em, x),
                ("RT", &unit.reading, em / 2., x + 1.1 * em),
            ] {
                let top = y + (height - glyphs.len() as f64 * size) / 2.;
                for (i, g) in glyphs.iter().enumerate() {
                    pending.push_str(g);
                    if g.trim().is_empty() {
                        continue;
                    }
                    let mut part = fragment(run, format!("{}__{}", run.id, children.len()));
                    resize(&mut part, size, size);
                    for (key, value) in [
                        ("at", format!("{left}mm {}mm", top + i as f64 * size)),
                        ("font-size", format!("{size}mm")),
                        ("line-height", "1".into()),
                        ("direction", "ltr".into()),
                        ("text-align", "center".into()),
                        ("@reading", std::mem::take(&mut pending)),
                        ("@composed-run", "true".into()),
                        ("content", format!("\"{g}\"")),
                    ] {
                        set(&mut part.props, key, value);
                    }
                    if paragraph {
                        set(&mut part.props, "@paragraph-direction", "ltr".into());
                        paragraph = false;
                    }
                    if !unit.reading.is_empty() {
                        set(&mut part.props, "@ruby-id", run.id.clone());
                        set(&mut part.props, "@ruby-role", role.into());
                    }
                    children.push(part);
                }
            }
            y += height;
        }
        start = end;
        if start < units.len() && units[start].newline() {
            pending.push_str(&units[start].base[0]);
            paragraph = true;
            start += 1;
        }
        offset += step;
    }
    let last = children
        .last_mut()
        .ok_or("Vertical text needs visible content")?;
    if !pending.is_empty() {
        let text = format!(
            "{}{pending}",
            get(&last.props, "@reading").unwrap_or_default()
        );
        set(&mut last.props, "@reading", text);
    }
    n.children = children;
    finish_group(n, w, h, h);
    set(&mut n.props, "@inline", "ltr".into());
    set(&mut n.props, "@vertical", mode.into());
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn vertical_columns_and_limits() {
        let compile = |body: &str| {
            crate::parse_document(&format!(
                "@version 0.8; document d {{ page p {{ {body} }} }}"
            ))
        };
        let frame = r#"text t {size:40mm 15mm; font-size:5mm; writing-mode:vertical-lr; content:"がきく。";}"#;
        let doc = compile(frame).unwrap();
        let parts = &doc.pages[0].layers[0].nodes[0].children;
        assert_eq!(
            parts.iter().map(content).collect::<Vec<_>>(),
            ["が", "き", "く", "。"]
        );
        assert_eq!(pair(&parts[2].props, "at").unwrap(), Some([6.25, 0.]));
        let annotated = frame.replace(
            r#"content:"がきく。";"#,
            r#"span word {content:"東京"; ruby:"とうきょう";}"#,
        );
        for bad in [
            frame.replace("40mm", "5mm"),
            annotated.replace("15mm", "10mm"),
            annotated.replace("vertical-lr", "horizontal-tb"),
            annotated.replace("とうきょう", ""),
            annotated.replace("ruby:", "footnote:"),
            frame.replace("content:", "columns:2; content:"),
        ] {
            assert!(compile(&bad).is_err(), "{bad}");
        }
    }
}
