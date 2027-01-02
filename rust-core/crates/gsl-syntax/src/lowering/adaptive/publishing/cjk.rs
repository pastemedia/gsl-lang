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
        matches!(
            self.base[0].as_str(),
            "\n" | "\r" | "\r\n" | "\u{85}" | "\u{2028}" | "\u{2029}"
        )
    }
    fn can_follow(&self, previous: &Self) -> bool {
        !"」』）］】〉》〕。、！？：；ーぁぃぅぇぉっゃゅょァィゥェォッャュョ"
            .contains(self.base[0].chars().next().unwrap())
            && !"「『（［【〈《〔".contains(previous.base.last().unwrap().chars().next().unwrap())
    }
}

struct Line {
    end: usize,
    after: usize,
    paragraph_end: bool,
}

struct Slot {
    line: Line,
    origin: f64,
    inset: f64,
    available: f64,
}

struct Region {
    reverse: bool,
    measure: f64,
    extent: f64,
    limits: [usize; 2],
}

impl Region {
    fn line(measure: f64, units: &[Unit], start: usize, em: f64, lookahead: bool) -> Line {
        let mut end = start;
        let mut used = 0.;
        while end < units.len() && !units[end].newline() {
            used += units[end].advance(em);
            if used > measure + 1e-8 {
                while end > start && !units[end].can_follow(&units[end - 1]) {
                    end -= 1;
                }
                if end == start && lookahead {
                    // Count a group too large for this frame as one future line.
                    end += 1;
                    while end < units.len()
                        && !units[end].newline()
                        && !units[end].can_follow(&units[end - 1])
                    {
                        end += 1;
                    }
                    break;
                }
                return Line {
                    end,
                    after: end,
                    paragraph_end: false,
                };
            }
            end += 1;
        }
        let hard = end < units.len() && units[end].newline();
        Line {
            end,
            after: end + usize::from(hard),
            paragraph_end: hard && units[end].base[0] != "\u{2028}",
        }
    }

    // Fit whole lines before emitting glyphs. As in styled flow, measure
    // widow lines at the outgoing width (height for vertical writing).
    fn rows(
        &self,
        units: &[Unit],
        start: usize,
        em: f64,
        thickness: f64,
        step: f64,
        exclusion: Option<&composition::Exclusion>,
    ) -> Result<Vec<Slot>, String> {
        let mut rows = vec![];
        let mut pos = start;
        let mut first = 0;
        let mut slot = 0;
        while pos < units.len() && slot as f64 * step + thickness <= self.extent + 1e-8 {
            let offset = slot as f64 * step;
            let origin = if self.reverse {
                self.extent - thickness - offset
            } else {
                offset
            };
            slot += 1;
            if slot > 50000 {
                return Err("Excessive blocked CJK lines".into());
            }
            let (inset, available) = exclusion.map_or((0., self.measure), |shape| {
                shape.interval(0., self.measure, origin, thickness)
            });
            if available <= 0. {
                continue;
            }
            let line = Self::line(available, units, pos, em, false);
            if line.after == pos {
                if available < self.measure - 1e-8 {
                    continue;
                }
                break;
            }
            pos = line.after;
            if line.paragraph_end {
                first = rows.len() + 1;
            }
            rows.push(Slot {
                line,
                origin,
                inset,
                available,
            });
        }
        if pos < units.len() && first < rows.len() {
            let [orphans, mut need] = self.limits;
            while need > 0 && pos < units.len() {
                let line = Self::line(self.measure, units, pos, em, true);
                need -= 1;
                pos = line.after;
                if line.paragraph_end {
                    break;
                }
            }
            let keep = (rows.len() - first).saturating_sub(need);
            rows.truncate(first + if keep >= orphans { keep } else { 0 });
        }
        Ok(rows)
    }
}

fn incompatible(n: &NodeAst) -> bool {
    n.props.iter().any(|p| {
        matches!(
            p.key.as_str(),
            "columns"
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

impl Composer {
    pub(super) fn compose_grid(
        &mut self,
        n: &mut NodeAst,
        mode: &str,
        targets: &mut [&mut NodeAst],
    ) -> Result<(), String> {
        let exclusion = self.exclusions.remove(&n.id);
        n.props
            .retain(|p| !matches!(p.key.as_str(), "@grid-mode" | "wrap-around" | "wrap-gap"));
        let breaks = compose(n, mode, targets, exclusion.as_ref())?;
        if !breaks.is_empty() {
            self.inline_breaks.insert(n.id.clone(), breaks);
        }
        Ok(())
    }
}

fn compose(
    n: &mut NodeAst,
    mode: &str,
    targets: &mut [&mut NodeAst],
    exclusion: Option<&composition::Exclusion>,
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
        if !paginate
            && get(&frame.props, "next-frame").is_none()
            && ["widows", "orphans"]
                .iter()
                .any(|k| get(&frame.props, k).is_some())
        {
            return Err("Widows and orphans require next-frame or paginate".into());
        }
        let (measure, extent) = if horizontal { (w, h) } else { (h, w) };
        regions.push(Region {
            reverse: mode == "vertical-rl",
            measure,
            extent,
            limits: minima(frame)?,
        });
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
            || get(&span.props, "widows").is_some()
            || get(&span.props, "orphans").is_some()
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
    let mut start = 0;
    let mut children = vec![];
    let mut pending = String::new();
    while start < units.len() {
        // Only the first authored frame has the sibling artwork.
        let shape = if ends.is_empty() { exclusion } else { None };
        let rows = regions[region].rows(&units, start, em, thickness, step, shape)?;
        let mut paragraph = true;
        for Slot {
            line,
            origin,
            inset,
            available,
        } in &rows
        {
            let origin = *origin;
            let end = line.end;
            let (base_axis, ruby_axis) = if horizontal {
                (origin + 0.6 * em, origin)
            } else {
                (origin, origin + 1.1 * em)
            };
            // Recompute after backtracking over prohibited punctuation breaks.
            let row = &units[start..end];
            let mut cursor =
                inset + (available - row.iter().map(|u| u.advance(em)).sum::<f64>()) * align;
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
            if line.after > end {
                pending.push_str(&units[end].base[0]);
                paragraph |= line.paragraph_end;
            }
            start = line.after;
        }
        if start < units.len() {
            if region + 1 < regions.len() {
                region += 1;
            } else if !paginate || (rows.is_empty() && shape.is_none()) {
                return Err("CJK text cannot fit the frame and paragraph limits".into());
            }
            ends.push(children.len());
        }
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
    fn vertical_limits_and_paragraph_boundaries() {
        let compile = |story: &str, options: &str| {
            crate::parse_document(&format!(
                r#"@version 0.8; document d {{page p {{ text t {{size:15mm 10mm; font-size:5mm; line-height:1;
                writing-mode:vertical-rl; {options} content:"{story}";}} }} }}"#
            ))
        };
        let opts = "paginate:true;orphans:2;widows:2;";
        for (story, expected) in [
            ("一二三四五六七八", ["一二三四", "五六七八"]),
            ("一二\u{2028}三四五六七八", ["一二三四", "五六七八"]),
            ("一二三四\u{2029}五六七八九十", ["一二三四", "五六七八九十"]),
        ] {
            let doc = compile(story, opts).unwrap();
            let pages: Vec<String> = doc
                .pages
                .iter()
                .map(|p| p.layers[0].nodes[0].children.iter().map(content).collect())
                .collect();
            assert_eq!(pages, expected);
            let reading: String = doc
                .pages
                .iter()
                .flat_map(|p| &p.layers[0].nodes[0].children)
                .map(|g| get(&g.props, "@reading").unwrap())
                .collect();
            assert_eq!(reading, story);
        }
        for bad in [
            "widows:2;",
            "paginate:true;orphans:0;",
            "paginate:true;widows:1.5;",
            "paginate:true;orphans:3;widows:2;",
        ] {
            assert!(compile("一二三四五六七八", bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn linked_ruby_limits_use_outgoing_measure() {
        let doc=crate::parse_document(r#"@version 0.8; document d {page p {
            text t {size:10mm 24mm; font-size:5mm; next-frame:b; widows:2; orphans:2;
                span first {content:"一二三四";} span place {content:"京都";ruby:"きょうと";} span last {content:"七八";}}
            text b {size:20mm 8mm;}
        }}"#).unwrap();
        let frames = &doc.pages[0].layers[0].nodes;
        assert_eq!(frames[0].children.len(), 4);
        assert_eq!(frames[1].children.len(), 8);
        assert_eq!(get(&frames[1].children[0].props, "@ruby-role"), Some("RB"));
    }

    #[test]
    fn oversized_ruby_counts_as_one_widow_line() {
        let doc = crate::parse_document(r#"@version 0.8; document d {page p {
            text t {size:10mm 24mm; font-size:5mm; next-frame:b; widows:2; orphans:2;
                span first {content:"一二三四五六";} span place {content:"日本橋";ruby:"にほんばし";}}
            text b {size:25mm 8mm;}
        }}"#).unwrap();
        let frames = &doc.pages[0].layers[0].nodes;
        assert_eq!(frames[0].children.len(), 4);
        assert_eq!(frames[1].children.len(), 10);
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
    fn wrap_reserves_ruby_lane_on_source_only() {
        let compile = |body: &str| {
            crate::parse_document(&format!(
                "@version 0.8; document d {{page p {{ {body} }} }}"
            ))
        };
        let story = r#"text t {at:5mm 5mm; size:8mm 20mm; font-size:5mm; writing-mode:vertical-lr;
            wrap-around:block; wrap-gap:1mm; paginate:true;
            span a {content:"京都";ruby:"きょうと";} span b {content:"一二三四";}}
            rect block {at:11mm 5mm;size:1mm 6mm;}"#;
        let doc = compile(story).unwrap();
        assert_eq!(doc.pages.len(), 2);
        let first = &doc.pages[0].layers[0].nodes[0].children;
        let second = &doc.pages[1].layers[0].nodes[0].children;
        assert_eq!(first.len(), 6);
        assert_eq!(pair(&first[0].props, "at").unwrap(), Some([0., 7.]));
        assert_eq!(pair(&second[0].props, "at").unwrap(), Some([0., 0.]));
        let linked = format!(
            "{} text u {{size:8mm 20mm;}}",
            story.replace("paginate:true", "next-frame:u")
        );
        let doc = compile(&linked).unwrap();
        assert_eq!(
            doc.pages[0].layers[0].nodes[2]
                .children
                .iter()
                .map(content)
                .collect::<String>(),
            "一二三四"
        );
        for bad in [
            story.replace("block;", "missing;"),
            story.replace("wrap-around:block;", ""),
            story
                .replace("1mm 6mm", "1mm 20mm")
                .replace("paginate:true;", ""),
            story.replace("1mm; paginate", "-1mm; paginate"),
        ] {
            assert!(compile(&bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn wrap_skips_blocked_columns_and_offsets_horizontal_ruby() {
        let doc = crate::parse_document(
            r#"@version 0.8; document d {page p {
            text t {size:15mm 20mm; font-size:5mm; line-height:1; writing-mode:vertical-rl;
                wrap-around:bar; content:"一二三四";}
            rect bar {at:10mm 0mm;size:5mm 20mm;}
            text h {at:5mm 30mm;size:16mm 20mm; font-size:5mm; wrap-around:block;wrap-gap:1mm;
                span a {content:"京都";ruby:"きょうと";} span b {content:"一二三";}}
            rect block {at:5mm 30mm;size:5mm 2mm;}
        }}"#,
        )
        .unwrap();
        let nodes = &doc.pages[0].layers[0].nodes;
        assert_eq!(
            pair(&nodes[0].children[0].props, "at").unwrap(),
            Some([5., 0.])
        );
        assert_eq!(
            pair(&nodes[2].children[0].props, "at").unwrap(),
            Some([6., 3.])
        );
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
