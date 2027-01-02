//! CJK grid. A ruby base and its reading are one break unit.
use super::*;
use unicode_segmentation::UnicodeSegmentation;

struct Sideways {
    phrase: bool,
    parts: Vec<NodeAst>,
    extent: f64,
    cells: usize,
    rtl: bool,
}

struct Unit {
    run: usize,
    sideways: Option<Sideways>,
    base: Vec<String>,
    reading: Vec<String>,
}

fn hard_break(g: &str) -> bool {
    matches!(g, "\n" | "\r" | "\r\n" | "\u{85}" | "\u{2028}" | "\u{2029}")
}

impl Unit {
    fn advance(&self, em: f64) -> f64 {
        self.sideways.as_ref().map_or_else(
            || (2 * self.base.len()).max(self.reading.len()),
            |word| word.cells,
        ) as f64
            * em
            / 2.
    }
    fn newline(&self) -> bool {
        hard_break(&self.base[0])
    }
    fn can_follow(&self, previous: &Self) -> bool {
        !"」』）］】〉》〕。、！？：；ーぁぃぅぇぉっゃゅょァィゥェォッャュョ"
            .contains(self.base[0].chars().next().unwrap())
            && !"「『（［【〈《〔"
                .contains(previous.base.last().unwrap().chars().next_back().unwrap())
    }
}

fn orientation<'a>(node: &'a NodeAst, default: &'a str) -> Result<&'a str, String> {
    match get(&node.props, "text-orientation").unwrap_or(default) {
        value @ ("mixed" | "upright" | "sideways" | "sideways-phrase") => Ok(value),
        _ => Err("Expected text-orientation: upright, mixed, sideways or sideways-phrase".into()),
    }
}

fn word_direction(g: &str) -> Option<&'static str> {
    use unicode_bidi::{
        bidi_class,
        BidiClass::{AL, R},
    };
    let c = g.chars().next().unwrap();
    if c.is_alphabetic() && matches!(bidi_class(c), R | AL) {
        Some("rtl")
    } else if c.is_ascii_alphanumeric()
        || (('\u{c0}'..='\u{24f}').contains(&c) && c.is_alphabetic())
        || matches!(c, '٠'..='٩' | '۰'..='۹')
    {
        Some("ltr")
    } else {
        None
    }
}

// An internal connector belongs to the same shaped word as its neighbours.
fn sideways_end(base: &[String], start: usize, orientation: &str) -> Option<usize> {
    let mut i = start + 1;
    if orientation == "sideways-phrase" && !hard_break(&base[start]) {
        while i < base.len() && !hard_break(&base[i]) {
            i += 1;
        }
    } else if orientation == "sideways" && !base[start].trim().is_empty() {
        while i < base.len() && !base[i].trim().is_empty() {
            i += 1;
        }
    } else if orientation == "mixed" {
        let kind = word_direction(&base[start])?;
        while i < base.len() {
            if word_direction(&base[i]) == Some(kind) {
                i += 1;
            } else if "-./:'’_־׳״٫٬".contains(&base[i])
                && i + 1 < base.len()
                && word_direction(&base[i + 1]) == Some(kind)
            {
                i += 2;
            } else {
                break;
            }
        }
    } else {
        return None;
    }
    Some(i)
}

// Compose adjacent phrase spans as a single unwrapped horizontal line. Hard
// breaks, upright characters and other orientations always end the group.
fn phrases(
    composer: &mut Composer,
    frame: &NodeAst,
    units: Vec<Unit>,
    em: f64,
) -> Result<Vec<Unit>, String> {
    let phrase = |u: &Unit| u.sideways.as_ref().is_some_and(|s| s.phrase);
    let mut input = units.into_iter().peekable();
    let mut result = Vec::new();
    while let Some(mut first) = input.next() {
        if phrase(&first) && input.peek().is_some_and(phrase) {
            let mut line = fragment(frame, String::new());
            line.props.retain(|p| p.key != "text-transform");
            resize(&mut line, 0., 0.);
            set(&mut line.props, "text-align", "left".into());
            set(&mut line.props, "direction", "auto".into());
            set(&mut line.props, "line-height", "1".into());
            let mut text = String::new();
            let mut add = |unit: &Unit| {
                let mut span = frame.children[unit.run].clone();
                span.props.retain(|p| p.key != "text-transform");
                set(&mut span.props, "content", format!("\"{}\"", unit.base[0]));
                set(&mut span.props, "line-height", "1".into());
                text.push_str(&unit.base[0]);
                line.children.push(span);
            };
            add(&first);
            while let Some(unit) = input.next_if(phrase) {
                add(&unit);
            }
            composer.inline(&mut line, &mut [])?;
            if line.children.is_empty() && !text.trim().is_empty() {
                return Err("A styled sideways phrase needs visible text".into());
            }
            let mut extent = if line.children.is_empty() { em } else { 0_f64 };
            for part in &line.children {
                let [x, _] = pair(&part.props, "at")?.unwrap();
                extent = extent.max(x + dimensions(part)?[0]);
            }
            first.base[0] = text;
            let style = first.sideways.as_mut().unwrap();
            style.rtl = get(&line.props, "@inline") == Some("rtl");
            style.cells = (extent / em * 2. - 1e-8).ceil().max(1.) as usize;
            style.extent = extent;
            style.parts = line.children;
        }
        result.push(first);
    }
    Ok(result)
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
    }) || !matches!(
        get(&n.props, "direction"),
        None | Some("auto" | "ltr" | "rtl")
    )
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
        let breaks = compose(self, n, mode, targets, exclusion.as_ref())?;
        if !breaks.is_empty() {
            self.inline_breaks.insert(n.id.clone(), breaks);
        }
        Ok(())
    }
}

fn compose(
    composer: &mut Composer,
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
    let default = orientation(n, "upright")?;
    let mut regions = Vec::new();
    for frame in std::iter::once(&*n).chain(targets.iter().map(|t| &**t)) {
        let [w, h] = dimensions(frame)?;
        if incompatible(frame)
            || get(&frame.props, "direction") == Some("rtl")
            || auto(frame)
            || w <= 0.
            || h <= 0.
        {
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
    let mut story = String::new();
    let mut limits = Vec::new();
    for span in &n.children {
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
        let orient = orientation(span, default)?;
        let direction = get(&span.props, "direction").unwrap_or("auto");
        if direction == "rtl"
            && (horizontal || orient == "upright" || get(&span.props, "ruby").is_some())
        {
            return Err(
                "Use RTL direction on a mixed or sideways vertical span without ruby".into(),
            );
        }
        if get(&run.props, "font-features").is_none_or(|v| v.trim_matches('"').is_empty()) {
            set(&mut run.props, "font-features", "\"kern=1\"".into());
        }
        story.push_str(&text);
        limits.push((story.len(), orient, direction));
        runs.push(run);
    }
    // Segment after concatenation so a change of style cannot split a
    // conjunct, combining sequence, emoji or CRLF between grid cells.
    let mut clusters = story.graphemes(true);
    let mut consumed = 0;
    let mut start = 0;
    for (index, (run, (end, orient, direction))) in runs.iter_mut().zip(limits).enumerate() {
        let span = &n.children[index];
        let split = consumed > start;
        let mut base = Vec::new();
        while consumed < end {
            let cluster = clusters.next().unwrap();
            consumed += cluster.len();
            base.push(cluster.to_owned());
            count += 1;
            if count > 10000 {
                return Err("Too many CJK glyphs".into());
            }
        }
        if (split || consumed > end) && get(&span.props, "ruby").is_some() {
            return Err("Ruby annotations must start and end at grapheme boundaries".into());
        }
        let text = &story[start..end];
        start = end;
        if let Some(value) = get(&span.props, "ruby") {
            if matches!(orient, "sideways" | "sideways-phrase") {
                return Err("Use upright or mixed orientation for ruby".into());
            }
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
                sideways: None,
                base,
                reading,
            });
        } else {
            let mut i = 0;
            while i < base.len() {
                let (word, sideways) = if let Some(end) = sideways_end(&base, i, orient) {
                    let word = base[i..end].concat();
                    let rtl = crate::is_rtl(direction, &word);
                    set(
                        &mut run.props,
                        "direction",
                        if rtl { "rtl" } else { "ltr" }.into(),
                    );
                    let width = composer.layout(run, &word, 0.)?.width;
                    i = end;
                    (
                        word,
                        Some(Sideways {
                            phrase: orient == "sideways-phrase",
                            parts: vec![],
                            extent: width,
                            cells: (width / em * 2. - 1e-8).ceil().max(1.) as usize,
                            rtl,
                        }),
                    )
                } else {
                    i += 1;
                    (base[i - 1].clone(), None)
                };
                units.push(Unit {
                    run: index,
                    sideways,
                    base: vec![word],
                    reading: vec![],
                });
            }
        }
        if count > 10000 {
            return Err("Too many CJK glyphs".into());
        }
    }
    let units = phrases(composer, n, units, em)?;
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
                if let Some(style) = unit.sideways.as_ref().filter(|s| !s.parts.is_empty()) {
                    let sign = if style.rtl { -1. } else { 1. };
                    for original in &style.parts {
                        let mut part = original.clone();
                        let [x, y] = pair(&part.props, "at")?.unwrap();
                        let width = dimensions(&part)?[0];
                        let offset = x + (width - style.extent) / 2.;
                        let px = base_axis + (em - width) / 2. - sign * y;
                        let py = cursor + (advance - em) / 2. + sign * offset;
                        part.id = format!(
                            "{}__{}",
                            part.id.rsplit_once("__").unwrap().0,
                            children.len()
                        );
                        resize(&mut part, width, em);
                        set(&mut part.props, "at", format!("{px}mm {py}mm"));
                        set(
                            &mut part.props,
                            "rotate",
                            if style.rtl { "-90deg" } else { "90deg" }.into(),
                        );
                        pending.push_str(get(&part.props, "@reading").unwrap_or_default());
                        set(&mut part.props, "@reading", std::mem::take(&mut pending));
                        part.props.retain(|p| p.key != "@paragraph-direction");
                        if paragraph {
                            set(&mut part.props, "@paragraph-direction", "ltr".into());
                            paragraph = false;
                        }
                        children.push(part);
                    }
                    cursor += advance;
                    continue;
                }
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
                        // Rotation uses the text-box center, so keep the pivot
                        // centered on the vertical slot reserved for the word.
                        let rtl = unit.sideways.as_ref().is_some_and(|word| word.rtl);
                        let width = if unit.sideways.is_some() {
                            set(
                                &mut part.props,
                                "rotate",
                                if rtl { "-90deg" } else { "90deg" }.into(),
                            );
                            advance
                        } else {
                            if !horizontal {
                                let features =
                                    get(&run.props, "font-features").unwrap().trim_matches('"');
                                set(
                                    &mut part.props,
                                    "font-features",
                                    format!("\"{features},vert=1,vrt2=1\""),
                                );
                            }
                            size
                        };
                        let x = x - (width - size) / 2.;
                        resize(&mut part, width, size);
                        for (key, value) in [
                            ("at", format!("{x}mm {y}mm")),
                            ("font-size", format!("{size}mm")),
                            ("line-height", "1".into()),
                            ("direction", if rtl { "rtl" } else { "ltr" }.into()),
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
    fn mixed_words_and_span_overrides() {
        let doc = crate::parse_document(
            r#"@version 0.8; document d {page p {
            text t {size:60mm 90mm; font-size:5mm; writing-mode:vertical-lr; text-orientation:mixed;
            span first {content:"朝08:30。Café";}
            span logo {text-orientation:upright;content:"AB";}
            span name {text-orientation:sideways;content:"S+T";}
            span note {content:"東";ruby:"ひがし";}}
        }}"#,
        )
        .unwrap();
        let parts = &doc.pages[0].layers[0].nodes[0].children;
        let rotated: Vec<_> = parts
            .iter()
            .filter(|g| get(&g.props, "rotate") == Some("90deg"))
            .map(content)
            .collect();
        assert_eq!(rotated, ["08:30", "Café", "S+T"]);
        assert_eq!(
            parts.iter().map(content).collect::<String>(),
            "朝08:30。CaféABS+T東ひがし"
        );
        assert_eq!(content(&parts[4]), "A");
        let [x, _] = pair(&parts[1].props, "at").unwrap().unwrap();
        let [w, h] = dimensions(&parts[1]).unwrap();
        assert!((x + (w - h) / 2.).abs() < 1e-7);
    }

    #[test]
    fn sideways_tokens_move_intact_and_reject_invalid_modes() {
        let compile = |body: &str| {
            crate::parse_document(&format!(
                "@version 0.8; document d {{page p {{ {body} }} }}"
            ))
        };
        let story = r#"text t {size:5mm 20mm; font-size:5mm; writing-mode:vertical-rl;
            text-orientation:mixed; paginate:true; content:"あいうGSL";}"#;
        let doc = compile(story).unwrap();
        assert_eq!(doc.pages.len(), 2);
        assert_eq!(content(&doc.pages[1].layers[0].nodes[0].children[0]), "GSL");
        let arabic = compile(&story.replace("GSL", "سلام")).unwrap();
        assert_eq!(
            content(&arabic.pages[1].layers[0].nodes[0].children[0]),
            "سلام"
        );
        for bad in [
            story.replace("mixed", "unknown"),
            story.replace("vertical-rl", "horizontal-tb"),
            story.replace("20mm", "4mm"),
            story.replace("mixed", "sideways").replace(
                r#"content:"あいうGSL";"#,
                r#"span a {content:"東";ruby:"ひがし";}"#,
            ),
        ] {
            assert!(compile(&bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn grid_clusters_cross_span_boundaries() {
        let story = r#"@version 0.8; document doc {page p {
            text t {size:60mm 60mm; font-size:5mm; writing-mode:vertical-lr;
            span head {content:"か";}
            span mark {content:"゙";fill:#aa4422;}
            span flag {content:"🇮";}
            span tail {content:"🇳क्";}
            span rest {content:"षिX";}}
        }}"#;
        let doc = crate::parse_document(story).unwrap();
        let parts = &doc.pages[0].layers[0].nodes[0].children;
        assert_eq!(
            parts.iter().map(content).collect::<Vec<_>>(),
            ["が", "🇮🇳", "क्षि", "X"]
        );
        assert_eq!(parts[0].id, "head__0");
        assert_eq!(parts[2].id, "tail__2");
        for boundary in ["head", "mark"] {
            let invalid = story.replace(
                &format!("span {boundary} {{"),
                &format!(r#"span {boundary} {{ruby:"が";"#),
            );
            assert!(crate::parse_document(&invalid)
                .unwrap_err()
                .contains("grapheme"));
        }
    }

    #[test]
    fn styled_sideways_phrase() {
        let story = r#"@version 0.8; document d {page p {
            text t {size:5mm 35mm; font-size:5mm; font-family:"DejaVu Sans";
            writing-mode:vertical-lr; text-orientation:sideways-phrase; paginate:true;
            span first {content:"سل";}
            span second {content:"ام ";fill:#234567;}
            span code {content:"GSL 42 A ";}
            span end {content:"שלום";}}
        }}"#;
        let doc = crate::parse_document(story).unwrap();
        assert_eq!(doc.pages.len(), 2);
        let first = &doc.pages[0].layers[0].nodes[0].children;
        let second = &doc.pages[1].layers[0].nodes[0].children;
        assert_eq!((first.len(), second.len()), (4, 2));
        assert!(first
            .iter()
            .all(|part| get(&part.props, "rotate") == Some("-90deg")));
        assert!(second
            .iter()
            .all(|part| get(&part.props, "rotate") == Some("90deg")));
        for part in &first[..2] {
            assert_eq!(get(&part.props, "@shape-text"), Some("سلام"));
        }
        assert_eq!(first[3].id, "code__3");
        assert_eq!(second[0].id, "code__4");
        assert_eq!(
            first
                .iter()
                .chain(second)
                .map(|p| get(&p.props, "@reading").unwrap())
                .collect::<String>(),
            "سلام GSL 42\u{2028}A שלום"
        );
        assert!(crate::parse_document(&story.replace("35mm", "22mm")).is_err());
    }

    #[test]
    fn sideways_phrase_pagination() {
        let story = r#"@version 0.8; document d {page p {
            text t {size:5mm 42mm; font-size:5mm; font-family:"DejaVu Sans";
            writing-mode:vertical-rl; text-orientation:sideways-phrase; paginate:true;
            content:"قطار GSL 42 Train 42 دبي";}
        }}"#;
        let doc = crate::parse_document(story).unwrap();
        assert_eq!(doc.pages.len(), 2);
        let mut phrases = doc
            .pages
            .iter()
            .flat_map(|p| &p.layers[0].nodes[0].children);
        for (label, rotation) in [("قطار GSL 42", "-90deg"), ("Train 42 دبي", "90deg")] {
            let phrase = phrases.next().unwrap();
            assert_eq!(content(phrase), label);
            assert_eq!(get(&phrase.props, "rotate"), Some(rotation));
        }
        assert!(phrases.next().is_none());
        assert!(crate::parse_document(&story.replace("42mm", "10mm")).is_err());
    }

    #[test]
    fn mixed_word_direction() {
        let doc = crate::parse_document(
            r#"@version 0.8; document d {page p {
            text t {size:70mm 100mm; font-family:"DejaVu Sans"; font-size:5mm;
            writing-mode:vertical-lr; text-orientation:mixed;
            span first {content:"Aمَرْحَبًا١٢:٣٠שָׁלוֹם";}
            span a {content:"سلام";direction:ltr;}
            span b {content:"42";direction:rtl;text-orientation:sideways;}}
        }}"#,
        )
        .unwrap();
        let parts = &doc.pages[0].layers[0].nodes[0].children;
        assert_eq!(
            parts.iter().map(content).collect::<Vec<_>>(),
            ["A", "مَرْحَبًا", "١٢:٣٠", "שָׁלוֹם", "سلام", "42"]
        );
        for (i, part) in parts.iter().enumerate() {
            let rtl = i % 2 == 1;
            assert_eq!(
                get(&part.props, "rotate"),
                Some(if rtl { "-90deg" } else { "90deg" })
            );
            assert_eq!(
                get(&part.props, "direction"),
                Some(if rtl { "rtl" } else { "ltr" })
            );
        }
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
