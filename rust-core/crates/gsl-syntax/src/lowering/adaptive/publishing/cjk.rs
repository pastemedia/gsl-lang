//! Upright CJK grid. A ruby base and its reading are one break unit.
use super::*;
use unicode_segmentation::UnicodeSegmentation;

struct Unit {
    run: usize,
    base: Vec<String>,
    reading: Vec<String>,
}

impl Unit {
    fn advance(&self, em: f64) -> f64 {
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
                | "widows"
                | "orphans"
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

pub(super) fn compose(
    n: &mut NodeAst,
    mode: &str,
    targets: &mut [&mut NodeAst],
) -> Result<Vec<usize>, String> {
    let paginate = match get(&n.props, "paginate") {
        Some("true") if !n.id.is_empty() && targets.is_empty() => true,
        None | Some("false") => false,
        _ => return Err("Use paginate: true or false on a named, unlinked CJK frame".into()),
    };
    let (em, leading) = metrics(n)?;
    let horizontal = mode == "horizontal-tb";
    let mut regions = Vec::new();
    for frame in std::iter::once(&*n).chain(targets.iter().map(|t| &**t)) {
        let [w, h] = dimensions(frame)?;
        if incompatible(frame) || auto(frame) || w <= 0. || h <= 0. {
            return Err("Use a fixed CJK frame without paragraph flow options".into());
        }
        regions.push(if horizontal { (w, h) } else { (h, w) });
    }
    let align = match get(&n.props, "text-align").unwrap_or("start") {
        "start" => 0.,
        "center" => 0.5,
        "end" => 1.,
        "left" if horizontal => 0.,
        "right" if horizontal => 1.,
        _ => return Err("Use start, center or end alignment in a CJK frame".into()),
    };
    if get(&n.props, "content").is_some() {
        return Err("Use a fixed CJK frame without paragraph flow options".into());
    }
    let mut runs = vec![];
    let mut units = vec![];
    let mut count = 0;
    for (index, span) in n.children.iter().enumerate() {
        if span.kind != "span"
            || span.id.is_empty()
            || !span.children.is_empty()
            || incompatible(span)
            || get(&span.props, "paginate").is_some()
            || get(&span.props, "next-frame").is_some()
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
        let features = if horizontal {
            if features.is_empty() {
                "kern=1".to_owned()
            } else {
                features.to_owned()
            }
        } else {
            format!("{features},vert=1,vrt2=1")
        };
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
            return Err("Too many CJK glyphs".into());
        }
        runs.push(run);
    }
    let thickness = if units.iter().any(|u| !u.reading.is_empty()) {
        1.6 * em
    } else {
        em
    };
    let step = thickness.max(leading);
    let mut region = 0;
    let mut ends = Vec::new();
    let mut offset = 0.;
    let mut start = 0;
    let mut children = vec![];
    let mut pending = String::new();
    let mut paragraph = true;
    while start < units.len() {
        let (measure, extent) = regions[region];
        if offset + thickness > extent + 1e-8 {
            if region + 1 < regions.len() {
                region += 1;
            } else if !paginate || offset == 0. {
                return Err("CJK text exceeds frame bounds".into());
            }
            ends.push(children.len());
            offset = 0.;
            paragraph = true;
            continue;
        }
        let origin = if mode == "vertical-rl" {
            extent - thickness - offset
        } else {
            offset
        };
        let (base_axis, ruby_axis) = if horizontal {
            (origin + 0.6 * em, origin)
        } else {
            (origin, origin + 1.1 * em)
        };
        let mut end = start;
        let mut used = 0.;
        while end < units.len() && !units[end].newline() {
            used += units[end].advance(em);
            if used > measure + 1e-8 {
                while end > start && !units[end].can_follow(&units[end - 1]) {
                    end -= 1;
                }
                break;
            }
            end += 1;
        }
        if end == start && !units[start].newline() {
            // Repeating the same line length cannot fit an indivisible group.
            if region + 1 == regions.len() {
                return Err("CJK group or punctuation exceeds line length".into());
            }
            region += 1;
            ends.push(children.len());
            offset = 0.;
            paragraph = true;
            continue;
        }
        // Recompute after backtracking over prohibited punctuation breaks.
        let row = &units[start..end];
        let mut cursor = (measure - row.iter().map(|u| u.advance(em)).sum::<f64>()) * align;
        for unit in row {
            let run = &runs[unit.run];
            let advance = unit.advance(em);
            for (role, glyphs, size, axis) in [
                ("RB", &unit.base, em, base_axis),
                ("RT", &unit.reading, em / 2., ruby_axis),
            ] {
                let first = cursor + (advance - glyphs.len() as f64 * size) / 2.;
                for (i, g) in glyphs.iter().enumerate() {
                    pending.push_str(g);
                    if g.trim().is_empty() {
                        continue;
                    }
                    let position = first + i as f64 * size;
                    let (x, y) = if horizontal {
                        (position, axis)
                    } else {
                        (axis, position)
                    };
                    let mut part = fragment(run, format!("{}__{}", run.id, children.len()));
                    resize(&mut part, size, size);
                    for (key, value) in [
                        ("at", format!("{x}mm {y}mm")),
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
            cursor += advance;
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
        .ok_or("CJK text needs visible content")?;
    if !pending.is_empty() {
        let text = format!(
            "{}{pending}",
            get(&last.props, "@reading").unwrap_or_default()
        );
        set(&mut last.props, "@reading", text);
    }
    let language = get(&n.props, "language").map(str::to_owned);
    let page_ends = if paginate {
        ends.push(children.len());
        std::mem::take(&mut ends)
    } else {
        vec![]
    };
    ends.resize(targets.len() + 1, children.len());
    let mut parts = children.into_iter();
    let mut first = 0;
    for (frame, end) in std::iter::once(n)
        .chain(targets.iter_mut().map(|t| &mut **t))
        .zip(ends)
    {
        frame.children = parts.by_ref().take(end - first).collect();
        first = end;
        let [w, h] = dimensions(frame)?;
        finish_group(frame, w, h, h);
        set(&mut frame.props, "@inline", "ltr".into());
        set(&mut frame.props, "@writing-mode", mode.into());
        if let Some(lang) = &language {
            set(&mut frame.props, "language", lang.clone());
        }
    }
    Ok(page_ends)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn horizontal_ruby_moves_with_its_base_and_centers_after_breaks() {
        let doc = crate::parse_document(
            r#"@version 0.8; document d {page p {
            text t { size:20mm 20mm; font-size:5mm; text-align:center;
                span pre {content:"朝の";}
                span word {content:"東京";ruby:"とうきょう";}
                span stop {content:"。";}
            }
        }}"#,
        )
        .unwrap();
        let group = &doc.pages[0].layers[0].nodes[0];
        assert_eq!(get(&group.props, "@writing-mode"), Some("horizontal-tb"));
        let at = |i: usize| pair(&group.children[i].props, "at").unwrap().unwrap();
        assert_eq!(at(0), [5., 3.]);
        assert_eq!(at(2), [2.5, 11.]);
        assert_eq!(at(4), [1.25, 8.]);
        assert_eq!(at(9), [13.75, 11.]);
    }

    #[test]
    fn linked_ruby_skips_short_frames_and_preserves_ids() {
        let compile = |body: &str| {
            crate::parse_document(&format!(
                "@version 0.8; document d {{page p {{ {body} }} }}"
            ))
        };
        let story = r#"text a {size:8mm 10mm; writing-mode:vertical-lr; font-size:5mm; next-frame:b;
            span pre {content:"朝の";} span word {content:"東京";ruby:"とうきょう";}}
            text b {size:8mm 10mm;next-frame:c;} text c {size:8mm 14mm;}"#;
        let doc = compile(story).unwrap();
        let frames = &doc.pages[0].layers[0].nodes;
        assert_eq!(frames[0].children.len(), 2);
        assert!(frames[1].children.is_empty());
        assert_eq!(frames[2].children.len(), 7);
        assert_eq!(frames[2].children[0].id, "word__2");
        assert!(compile(&story.replace("14mm", "10mm")).is_err());
        assert!(compile(&story.replace("next-frame:b", "paginate:true")).is_err());
        assert!(compile(&story.replace("next-frame:b", "paginate:true;next-frame:b")).is_err());
    }

    #[test]
    fn vertical_plain_pagination_keeps_graphemes() {
        let doc = crate::parse_document(
            r#"@version 0.8; document d {page p {
            text t {size:5mm 10mm; writing-mode:vertical-rl; font-size:5mm;
                paginate:true; content:"がきくけこ";}
        }}"#,
        )
        .unwrap();
        let pages: Vec<String> = doc
            .pages
            .iter()
            .map(|page| {
                page.layers[0].nodes[0]
                    .children
                    .iter()
                    .map(content)
                    .collect()
            })
            .collect();
        assert_eq!(pages, ["がき", "くけ", "こ"]);
    }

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
            annotated
                .replace("vertical-lr", "horizontal-tb")
                .replace("40mm", "10mm"),
            annotated.replace("とうきょう", ""),
            annotated.replace("ruby:", "footnote:"),
            frame.replace("content:", "columns:2; content:"),
        ] {
            assert!(compile(&bad).is_err(), "{bad}");
        }
    }
}
