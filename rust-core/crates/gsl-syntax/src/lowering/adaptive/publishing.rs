//! Measure in a 128-unit em, matching the SVG outline renderer. Line offsets
//! are UTF-8 byte indices into the original story, including paragraph breaks.
mod cjk;
mod composition;
mod contents;
mod cursive;
pub(super) mod fit;
mod hyphenation;
mod inline;
pub(super) mod navigation;
pub(super) mod notes;
mod tables;

/// Expand fixed tables into semantic cells when preparing a native reader PDF.
pub fn expand_reader_tables(doc: &mut DocumentAst) -> Result<(), String> {
    fn expand(nodes: &mut [NodeAst]) -> Result<(), String> {
        for n in nodes {
            if n.kind == "table" {
                *n = tables::split(n, "")?.remove(0);
            } else {
                expand(&mut n.children)?;
            }
        }
        Ok(())
    }
    for layer in doc.pages.iter_mut().flat_map(|page| &mut page.layers) {
        expand(&mut layer.nodes)?;
    }
    crate::validate_ids(doc)
}
use super::{get, length, pair, set, DocumentAst, NodeAst};
use cosmic_text::{Attrs, Family, FeatureTag, FontFeatures, FontSystem, Weight, Wrap};
use std::collections::{HashMap, HashSet};

#[derive(Default)]
pub(crate) struct Composer {
    fonts: Option<FontSystem>,
    inline_breaks: HashMap<String, Vec<usize>>,
    exclusions: HashMap<String, composition::Exclusion>,
}

fn content(n: &NodeAst) -> &str {
    crate::string_content(get(&n.props, "content").unwrap_or(""))
}
fn transformed(n: &NodeAst) -> String {
    crate::transform_text(content(n), get(&n.props, "text-transform"))
}
fn metrics(n: &NodeAst) -> Result<(f64, f64), String> {
    let size = length(get(&n.props, "font-size").unwrap_or("12pt"))?;
    let step = size
        * get(&n.props, "line-height")
            .unwrap_or("1.25")
            .parse::<f64>()
            .map_err(|_| "Invalid line height")?;
    if size <= 0. || !step.is_finite() || step <= 0. {
        return Err("Expected positive text metrics".into());
    }
    Ok((size, step))
}
fn dimensions(n: &NodeAst) -> Result<[f64; 2], String> {
    Ok(pair(&n.props, "size")?.unwrap_or_default())
}
fn resize(n: &mut NodeAst, w: f64, h: f64) {
    set(&mut n.props, "size", format!("{w}mm {h}mm"))
}
fn auto(n: &NodeAst) -> bool {
    get(&n.props, "@auto").is_some()
}
fn check_height(n: &NodeAst, h: f64, used: f64) -> Result<(), String> {
    if !auto(n) && h > 0. && used > h + 1e-8 && get(&n.props, "overflow") == Some("error") {
        return Err(format!("Text exceeds frame {}", n.id));
    }
    Ok(())
}

struct Layout {
    anchors: [Vec<cursive::Stroke>; 2],
    missing_glyphs: usize,
    starts: Vec<usize>,
    width: f64,
}
impl Layout {
    // Evaluate both minima on the source frame's measured lines. The
    // continuation may subsequently rewrap at a different width.
    fn split(
        &self,
        text: &str,
        from: usize,
        capacity: usize,
        orphans: usize,
        widows: usize,
    ) -> usize {
        let capacity = from.saturating_add(capacity);
        let Some(&cut) = self.starts.get(capacity) else {
            return text.len();
        };
        if (orphans == 1 && widows == 1) || text[..cut].ends_with('\n') {
            return cut;
        }
        let base = self.starts[from];
        let start = text[base..cut].rfind('\n').map_or(base, |i| base + i + 1);
        let end = text[cut..].find('\n').map_or(text.len(), |i| cut + i);
        let first = self.starts.partition_point(|&x| x < start);
        let after = self.starts.partition_point(|&x| x <= end);
        let keep = capacity.min(after.saturating_sub(widows));
        if keep.saturating_sub(first) < orphans {
            start
        } else {
            self.starts[keep]
        }
    }

    fn lines(&self, text: &str) -> String {
        self.starts
            .iter()
            .enumerate()
            .map(|(i, &start)| {
                text[start..self.starts.get(i + 1).copied().unwrap_or(text.len())].trim_end()
            })
            .collect::<Vec<_>>()
            .join("\n")
    }
}
fn minima(frame: &NodeAst) -> Result<[usize; 2], String> {
    let minimum = |key: &str| {
        get(&frame.props, key)
            .unwrap_or("1")
            .parse::<usize>()
            .ok()
            .filter(|&n| n > 0)
            .ok_or_else(|| format!("Expected positive integer {key} on {}", frame.id))
    };
    Ok([minimum("orphans")?, minimum("widows")?])
}

impl Composer {
    fn layout(&mut self, n: &NodeAst, text: &str, width: f64) -> Result<Layout, String> {
        self.measure_range(n, text, width, None)
    }

    // Measure a byte range in a complete shaping run. A ligature that crosses
    // a paint boundary shares its advance between the contributing letters.
    fn measure_range(
        &mut self,
        n: &NodeAst,
        text: &str,
        width: f64,
        mut range: Option<(&std::ops::Range<usize>, &mut [f64; 2])>,
    ) -> Result<Layout, String> {
        let (size, _) = metrics(n)?;
        let scale = size / 128.;
        let mut result = Layout {
            anchors: Default::default(),
            starts: vec![],
            width: 0.,
            missing_glyphs: 0,
        };
        let mut offset = 0;
        let names = get(&n.props, "font-family").unwrap_or("Noto Sans");
        let weight = match get(&n.props, "font-weight") {
            Some("bold") => 700,
            Some(w) => w.parse().unwrap_or(400),
            None => 400,
        };
        let axes = crate::variations::Axes::parse(
            get(&n.props, "font-variations"),
            get(&n.props, "font-optical-sizing"),
            size,
            weight,
        )?;
        let mut settings = FontFeatures::new();
        for item in get(&n.props, "font-features")
            .unwrap_or("")
            .trim_matches('"')
            .split(',')
            .filter(|s| !s.is_empty())
        {
            let (tag, value) = item.trim().split_once('=').unwrap_or((item.trim(), "1"));
            settings.set(
                FeatureTag::new(
                    tag.as_bytes()
                        .try_into()
                        .map_err(|_| "Expected four character feature tag")?,
                ),
                value.parse().map_err(|_| "Invalid font feature")?,
            );
        }
        let spacing = length(get(&n.props, "letter-spacing").unwrap_or("0"))?;
        let system = if cfg!(target_arch = "wasm32") {
            None
        } else {
            Some(self.fonts.get_or_insert_with(FontSystem::new))
        };
        if let Some(fonts) = system.filter(|s| s.db().faces().next().is_some()) {
            let family = names
                .split(',')
                .map(|s| s.trim().trim_matches('"'))
                .find(|name| {
                    fonts
                        .db()
                        .faces()
                        .any(|f| f.families.iter().any(|(s, _)| s == name))
                })
                .unwrap_or("Noto Sans");
            let attrs = Attrs::new()
                .family(Family::Name(family))
                .weight(Weight(weight))
                .font_features(settings)
                .letter_spacing((spacing / size) as f32);
            for paragraph in text.split('\n') {
                result.starts.push(offset);
                let mark = match get(&n.props, "direction") {
                    Some("rtl") => "\u{200f}",
                    Some("ltr") => "\u{200e}",
                    _ => "",
                };
                let buf = axes.layout(
                    fonts,
                    &format!("{mark}{paragraph}"),
                    &attrs,
                    (width > 0.).then_some((width / scale) as f32),
                    Wrap::WordOrGlyph,
                    160.,
                );
                for (i, (line_w, glyphs)) in buf.rows().enumerate() {
                    result.missing_glyphs += glyphs.iter().filter(|g| g.glyph_id == 0).count();
                    result.width = result.width.max(line_w as f64 * scale);
                    if let Some((slice, advances)) = range.as_mut() {
                        if text.starts_with('\u{200d}') || text.ends_with('\u{200d}') {
                            result.anchors = cursive::anchors(fonts, glyphs, line_w, size, &axes);
                        }
                        for g in glyphs {
                            let start = g.start.saturating_sub(mark.len());
                            let end = g.end.saturating_sub(mark.len()).min(text.len());
                            if end <= start {
                                continue;
                            }
                            let width = g.w as f64 * scale;
                            for (index, edge) in [slice.start, slice.end].into_iter().enumerate() {
                                if edge >= end {
                                    advances[index] += width;
                                } else if edge > start {
                                    advances[index] += width
                                        * text[start..edge].chars().count() as f64
                                        / text[start..end].chars().count() as f64;
                                }
                            }
                        }
                    }
                    if i > 0 {
                        if let Some(start) = glyphs.iter().map(|g| g.start).min() {
                            let start = start.saturating_sub(mark.len());
                            if offset + start > *result.starts.last().unwrap() {
                                result.starts.push(offset + start)
                            }
                        }
                    }
                }
                offset += paragraph.len() + 1;
            }
        } else {
            // No font database in the string-only WebAssembly API.
            let estimate = |s: &str| {
                s.chars()
                    .filter(|c| !matches!(c, '\u{200c}' | '\u{200d}'))
                    .count() as f64
                    * (size * 0.55 + spacing)
            };
            if let Some((slice, advances)) = range {
                for (i, edge) in [slice.start, slice.end].into_iter().enumerate() {
                    advances[i] = estimate(&text[..edge]);
                }
            }
            for line in text.split('\n') {
                result.starts.push(offset);
                let mut used = 0.;
                for word in line.split_inclusive(char::is_whitespace) {
                    let w = estimate(word);
                    if width > 0. && used > 0. && used + w > width {
                        result.starts.push(offset);
                        used = 0.
                    }
                    used += w;
                    result.width = result.width.max(used);
                    offset += word.len();
                }
                offset += 1;
            }
        }
        Ok(result)
    }

    pub(super) fn reflow(&mut self, n: &mut NodeAst, size: &mut [f64; 2]) -> Result<(), String> {
        if auto(n) && dimensions(n)?[0] != size[0] {
            resize(n, size[0], 0.);
            self.measure(n)?;
            size[1] = dimensions(n)?[1];
        }
        Ok(())
    }
    pub(super) fn measure(&mut self, n: &mut NodeAst) -> Result<(), String> {
        if n.kind != "text" || !auto(n) {
            return Ok(());
        }
        let [w, _] = dimensions(n)?;
        if !n.children.is_empty() || get(&n.props, "columns").is_some() {
            let mut preview = n.clone();
            self.compose(&mut preview)?;
            resize(n, w, dimensions(&preview)?[1]);
            return Ok(());
        }
        apply_kerning(n)?;
        let (_, step) = metrics(n)?;
        let h = self.layout(n, &transformed(n), w)?.starts.len() as f64 * step;
        resize(n, w, h);
        Ok(())
    }

    pub(super) fn compose(&mut self, n: &mut NodeAst) -> Result<(), String> {
        let enabled = |key, on, off| match get(&n.props, key) {
            Some(s) if s == on => Ok(true),
            Some(s) if s != off => Err(format!("Expected {key}: {on} or {off}")),
            _ => Ok(false),
        };
        let balance = enabled("text-wrap", "balance", "normal")?;
        let optical = enabled("optical-margin", "auto", "none")?;
        let kashida = enabled("text-justify", "kashida", "inter-word")?;
        if kashida && get(&n.props, "text-align") != Some("justify") {
            return Err("Kashida requires text-align: justify".into());
        }
        let mode = get(&n.props, "writing-mode")
            .unwrap_or("horizontal-tb")
            .to_owned();
        let vertical = match mode.as_str() {
            "horizontal-tb" => false,
            "vertical-rl" | "vertical-lr" => true,
            _ => return Err("Invalid writing mode".into()),
        };
        if get(&n.props, "ruby").is_some()
            || n.children
                .iter()
                .any(|s| get(&s.props, "writing-mode").is_some())
        {
            return Err("Set writing-mode on the frame and ruby on a span".into());
        }
        if !vertical
            && std::iter::once(&*n)
                .chain(n.children.iter())
                .any(|s| get(&s.props, "text-orientation").is_some())
        {
            return Err("Text orientation requires vertical writing".into());
        }
        let grid = vertical || n.children.iter().any(|s| get(&s.props, "ruby").is_some());
        if balance || optical || kashida || grid {
            if auto(n) || ((balance || optical) && get(&n.props, "wrap-around").is_some()) {
                return Err(
                    "Use a fixed frame and omit shape exclusions for balancing or optical margins"
                        .into(),
                );
            }
            // Use the same Unicode break opportunities and shaped widths
            // for a literal paragraph as for a sequence of styled spans.
            if n.children.is_empty() {
                let value = get(&n.props, "content")
                    .ok_or("Composed text needs content or spans")?
                    .to_owned();
                let mut span = NodeAst {
                    kind: "span".into(),
                    id: format!("{}__body", n.id),
                    props: vec![],
                    children: vec![],
                };
                set(&mut span.props, "content", value);
                n.props.retain(|p| p.key != "content");
                n.children.push(span);
            }
        }
        if grid {
            let linked = get(&n.props, "next-frame").is_some();
            let wrapped = get(&n.props, "wrap-around").is_some();
            if !wrapped && get(&n.props, "wrap-gap").is_some() {
                return Err("wrap-gap needs wrap-around".into());
            }
            if wrapped && get(&n.props, "rotate").is_some() {
                return Err("CJK wrapping needs an unrotated frame".into());
            }
            if linked || wrapped {
                if n.id.is_empty()
                    || (linked && get(&n.props, "paginate").is_some_and(|v| v != "false"))
                {
                    return Err(
                        "Use a named CJK frame and choose either links or pagination".into(),
                    );
                }
                set(&mut n.props, "@grid-mode", mode);
                return Ok(());
            }
            return self.compose_grid(n, &mode, &mut []);
        }
        if n.children.is_empty() {
            apply_kerning(n)?;
        }
        let direction = get(&n.props, "direction").unwrap_or("auto");
        if !matches!(direction, "auto" | "rtl" | "ltr") {
            return Err("Expected text direction auto, rtl or ltr".into());
        }
        let rtl = crate::is_rtl(direction, content(n));
        let align = get(&n.props, "text-align").unwrap_or("start");
        if !matches!(
            align,
            "left" | "right" | "start" | "end" | "center" | "justify"
        ) {
            return Err("Invalid text alignment".into());
        }
        let composition_fields = n.props.iter().any(|p| {
            matches!(
                p.key.as_str(),
                "hyphens"
                    | "baseline-grid"
                    | "paragraph-gap"
                    | "hanging-indent"
                    | "first-line-indent"
                    | "wrap-around"
                    | "wrap-gap"
            )
        });
        if align != "justify" && !composition_fields && n.children.is_empty() {
            if matches!(align, "start" | "end") && (rtl || get(&n.props, "text-align").is_some()) {
                let right = (align == "start") == rtl;
                set(
                    &mut n.props,
                    "text-align",
                    if right { "right" } else { "left" }.into(),
                );
            }
            if rtl {
                set(&mut n.props, "direction", "rtl".into());
            }
        }
        let linked = get(&n.props, "next-frame").is_some();
        let paginate = match get(&n.props, "paginate") {
            Some("true") => true,
            None | Some("false") => false,
            _ => return Err("Expected paginate: true or false".into()),
        };
        if paginate && linked {
            return Err("Choose paginate or next-frame".into());
        }
        if !linked
            && !paginate
            && (n.children.is_empty() || get(&n.props, "columns").is_none())
            && ["widows", "orphans"]
                .iter()
                .any(|k| get(&n.props, k).is_some())
        {
            return Err("Widows and orphans require next-frame or paginate".into());
        }
        let columns = get(&n.props, "columns");
        if (linked || paginate)
            && (auto(n) || n.id.is_empty() || (n.children.is_empty() && columns.is_some()))
        {
            return Err("Use named fixed frames and put columns on a styled story or an unlinked plain frame".into());
        }
        if !n.children.is_empty() {
            if !content(n).is_empty() {
                return Err("Cannot combine spans with content".into());
            }
            if get(&n.props, "wrap-around").is_some() || get(&n.props, "wrap-gap").is_some() {
                if auto(n) || get(&n.props, "rotate").is_some() {
                    return Err("Styled wrapping needs a fixed unrotated frame".into());
                }
                return Ok(());
            }
            if linked {
                return Ok(());
            }
            return self.inline(n, &mut []);
        }
        if let Some(raw) = columns {
            let count = raw
                .parse::<usize>()
                .ok()
                .filter(|v| (1..=1024).contains(v))
                .ok_or("Invalid column count")?;
            return self.columns(n, count);
        }
        Ok(())
    }

    fn columns(&mut self, n: &mut NodeAst, count: usize) -> Result<(), String> {
        let [w, h] = dimensions(n)?;
        let gap = length(get(&n.props, "column-gap").unwrap_or("0"))?;
        let width = (w - gap * (count - 1) as f64) / count as f64;
        if gap < 0. || width <= 0. {
            return Err("Invalid column width or gap".into());
        }
        let (_, step) = metrics(n)?;
        let text = transformed(n);
        let starts = self.layout(n, &text, width)?.starts;
        let per = starts.len().div_ceil(count);
        check_height(n, h, per as f64 * step)?;
        for (i, chunk) in starts.chunks(per).enumerate() {
            let end = starts.get((i + 1) * per).copied().unwrap_or(text.len());
            let position = if get(&n.props, "direction") == Some("rtl") {
                count - 1 - i
            } else {
                i
            };
            let mut col = fragment(n, format!("{}_col{}", n.id, i + 1));
            set(
                &mut col.props,
                "content",
                format!("\"{}\"", text[chunk[0]..end].trim_end()),
            );
            set(
                &mut col.props,
                "at",
                format!("{}mm 0mm", position as f64 * (width + gap)),
            );
            resize(
                &mut col,
                width,
                if auto(n) || h == 0. {
                    step * chunk.len() as f64
                } else {
                    h
                },
            );
            n.children.push(col);
        }
        set(&mut n.props, "@reading", text);
        finish_group(n, w, h, per as f64 * step);
        Ok(())
    }

    // Measure the story once. Only the text frame and its layer continue,
    // so a cover illustration or heading is never repeated by accident.
    fn paginate(&mut self, doc: &mut DocumentAst) -> Result<(), String> {
        let mut pages = Vec::new();
        for mut page in std::mem::take(&mut doc.pages) {
            let mut extra = Vec::new();
            let mut found = false;
            for layer in &mut page.layers {
                let continuation = |node: NodeAst, suffix: &str| {
                    let next_layer = crate::LayerAst {
                        implicit: layer.implicit,
                        id: if layer.implicit {
                            layer.id.clone()
                        } else {
                            format!("{}{suffix}", layer.id)
                        },
                        props: layer.props.clone(),
                        is_plate: false,
                        nodes: vec![node],
                    };
                    crate::PageAst {
                        id: format!("{}{suffix}", page.id),
                        props: page.props.clone(),
                        layers: vec![next_layer],
                    }
                };
                for n in &mut layer.nodes {
                    if n.kind == "table"
                        && get(&n.props, "merge-cells").is_some()
                        && get(&n.props, "rows-per-page").is_none()
                    {
                        *n = tables::split(n, "")?.remove(0);
                        continue;
                    }
                    if let Some(raw) = get(&n.props, "rows-per-page") {
                        if found
                            || layer.is_plate
                            || n.kind != "table"
                            || get(&n.props, "paginate").is_some()
                        {
                            return Err("Use one paginated table or story per page".into());
                        }
                        found = true;
                        let mut parts = tables::split(n, raw)?.into_iter();
                        *n = parts.next().ok_or("Empty table")?;
                        for (i, part) in parts.enumerate() {
                            extra.push(continuation(part, &format!("__p{}", i + 2)));
                        }
                        continue;
                    }
                    if get(&n.props, "paginate") != Some("true") {
                        continue;
                    }
                    let styled = get(&n.props, "@inline").is_some();
                    if found || (!styled && n.kind != "text") || layer.is_plate {
                        return Err(
                            "Use one top-level paginated text frame per page outside plates".into(),
                        );
                    }
                    found = true;
                    if get(&n.props, "toc").is_some() {
                        continue;
                    }
                    n.props.retain(|p| p.key != "paginate");
                    if styled {
                        let breaks = self
                            .inline_breaks
                            .remove(&n.id)
                            .ok_or("Missing styled page breaks")?;
                        let mut children = std::mem::take(&mut n.children).into_iter();
                        let template = n.clone();
                        let mut start = 0;
                        for (i, end) in breaks.into_iter().enumerate() {
                            let parts = children.by_ref().take(end - start).collect();
                            if i == 0 {
                                n.children = parts;
                            } else {
                                let suffix = format!("__p{}", i + 1);
                                let mut node = template.clone();
                                node.id.push_str(&suffix);
                                node.children = parts;
                                extra.push(continuation(node, &suffix));
                            }
                            start = end;
                        }
                        continue;
                    }
                    let [w, h] = dimensions(n)?;
                    let capacity = (h / metrics(n)?.1 + 1e-8) as usize;
                    if capacity == 0 || w <= 0. {
                        return Err(format!("Frame {} must fit at least one line", n.id));
                    }
                    let [orphans, widows] = minima(n)?;
                    let text = transformed(n);
                    n.props.retain(|p| p.key != "text-transform");
                    let layout = self.layout(n, &text, w)?;
                    let mut from = 0;
                    loop {
                        let start = layout.starts[from];
                        let end = layout.split(&text, from, capacity, orphans, widows);
                        if end == start && end < text.len() {
                            return Err(format!("Paragraph minima prevent pagination in {}", n.id));
                        }
                        let part = if end == text.len() {
                            &text[start..]
                        } else {
                            text[start..end].trim_end_matches(['\r', '\n', ' '])
                        };
                        let value = format!("\"{part}\"");
                        if from == 0 {
                            set(&mut n.props, "content", value);
                        } else {
                            let suffix = format!("__p{}", extra.len() + 2);
                            let mut node = n.clone();
                            node.id.push_str(&suffix);
                            set(&mut node.props, "content", value);
                            extra.push(continuation(node, &suffix));
                        }
                        if end == text.len() {
                            break;
                        }
                        from = layout.starts.partition_point(|&i| i < end);
                    }
                }
            }
            navigation::repeat_numbers(&page, &mut extra);
            pages.push(page);
            pages.extend(extra);
        }
        doc.pages = pages;
        Ok(())
    }

    pub(super) fn stories(&mut self, doc: &mut DocumentAst) -> Result<(), String> {
        self.paragraphs(doc)?;
        navigation::number_headings(doc)?;
        notes::resolve(doc)?;
        self.paginate(doc)?;
        contents::expand(doc, self)?;
        navigation::resolve(doc)?;
        let mut frames = HashMap::new();
        let mut links = HashMap::new();
        let mut incoming = HashSet::new();
        let mut pending: Vec<_> = doc
            .pages
            .iter_mut()
            .flat_map(|p| &mut p.layers)
            .flat_map(|l| &mut l.nodes)
            .collect();
        while let Some(n) = pending.pop() {
            if get(&n.props, "paginate") == Some("true") || get(&n.props, "rows-per-page").is_some()
            {
                return Err("Pagination requires a top-level text frame or table".into());
            }
            if let Some(target) = get(&n.props, "next-frame") {
                if n.kind != "text" || target.is_empty() || !incoming.insert(target.to_owned()) {
                    return Err(format!("Invalid or duplicate link to {target}"));
                }
                links.insert(n.id.clone(), target.to_owned());
            }
            if n.kind == "text" {
                if n.id.is_empty() {
                    self.finish(n)?
                } else {
                    frames.insert(n.id.clone(), n);
                }
            } else {
                pending.extend(&mut n.children)
            }
        }
        for target in &incoming {
            if !frames
                .get(target)
                .is_some_and(|n| content(n).is_empty() && n.children.is_empty())
            {
                return Err(format!("Expected empty text frame {target}"));
            }
        }
        let mut visited = 0;
        for head in links.keys().filter(|name| !incoming.contains(*name)) {
            let mut name = head;
            if !frames[name].children.is_empty() {
                let source = frames.remove(name).unwrap();
                let mut targets = Vec::new();
                while let Some(next) = links.get(name) {
                    targets.push(frames.remove(next).ok_or("Unknown linked frame")?);
                    name = next;
                    visited += 1;
                }
                if let Some(mode) = get(&source.props, "@grid-mode").map(str::to_owned) {
                    self.compose_grid(source, &mode, &mut targets)?;
                } else {
                    self.inline(source, &mut targets)?;
                }
                for frame in std::iter::once(source).chain(targets) {
                    frame
                        .props
                        .retain(|p| !matches!(p.key.as_str(), "next-frame" | "orphans" | "widows"));
                    for part in &mut frame.children {
                        self.finish(part)?;
                    }
                }
                continue;
            }
            let story = content(frames[name]).to_owned();
            let mut rest = story.as_str();
            while let Some(next) = links.get(name) {
                let frame = frames.get_mut(name).unwrap();
                let [w, h] = dimensions(frame)?;
                let capacity = (h / metrics(frame)?.1 + 1e-8) as usize;
                if capacity == 0 || w <= 0. {
                    return Err(format!("Frame {name} must fit at least one line"));
                }
                let layout = self.layout(frame, rest, w)?;
                let [orphans, widows] = minima(frame)?;
                let split = layout.split(rest, 0, capacity, orphans, widows);
                set(
                    &mut frame.props,
                    "content",
                    format!("\"{}\"", rest[..split].trim_end()),
                );
                rest = &rest[split..];
                name = next;
                visited += 1;
            }
            set(
                &mut frames.get_mut(name).unwrap().props,
                "content",
                format!("\"{rest}\""),
            );
        }
        if visited != links.len() {
            return Err("Cycle in text frame links".into());
        }
        for n in frames.into_values() {
            self.finish(n)?
        }
        composition::binding(doc)
    }
    fn finish(&mut self, n: &mut NodeAst) -> Result<(), String> {
        if get(&n.props, "@page-notes").is_some() || get(&n.props, "@plain-note").is_some() {
            return Ok(());
        }
        let [w, h] = dimensions(n)?;
        // Paragraph composition already chose the break. Do not wrap again
        // when rounding or contextual shaping changes the measured width.
        let wrap_width = if get(&n.props, "@composed-run").is_some() {
            0.
        } else {
            w
        };
        let display = get(&n.props, "@elongated")
            .map(str::to_owned)
            .unwrap_or_else(|| transformed(n));
        self.fit_text(n, &display)?;
        let layout = self.layout(n, &display, wrap_width)?;
        let height = metrics(n)?.1 * layout.starts.len() as f64;
        check_height(n, h, height)?;
        if auto(n) {
            resize(n, w, height)
        }
        let lines = layout.lines(&display);
        if get(&n.props, "@toc").is_some() {
            let mut pages = vec![];
            for entry in transformed(n).lines() {
                let (_, target) = entry
                    .rsplit_once('·')
                    .ok_or("Missing contents destination")?;
                let rows = self.layout(n, entry, w)?.starts.len();
                pages.extend(std::iter::repeat_n(target.trim().to_owned(), rows));
            }
            set(&mut n.props, "@link-pages", pages.join(" "));
        }
        n.props.retain(|p| {
            !matches!(
                p.key.as_str(),
                "@auto" | "paginate" | "next-frame" | "widows" | "orphans"
            )
        });
        if layout.missing_glyphs > 0 {
            set(
                &mut n.props,
                "@missing-glyphs",
                layout.missing_glyphs.to_string(),
            );
        }
        set(&mut n.props, "@lines", lines);
        Ok(())
    }
}

// Resolve the high-level switch into OpenType features, so measurement,
// SVG and PDF all get the same kerning without a second GIR property.
fn apply_kerning(n: &mut NodeAst) -> Result<(), String> {
    let kern = match get(&n.props, "font-kerning") {
        Some("normal") => "kern=1",
        Some("none") => "kern=0",
        None | Some("auto") => return Ok(()),
        _ => return Err("Expected font-kerning: auto, normal or none".into()),
    };
    let mut features: Vec<_> = get(&n.props, "font-features")
        .unwrap_or("")
        .trim_matches('"')
        .split(',')
        .map(str::trim)
        .filter(|f| !f.is_empty() && *f != "kern" && !f.starts_with("kern="))
        .collect();
    features.push(kern);
    let value = format!("\"{}\"", features.join(","));
    set(&mut n.props, "font-features", value);
    Ok(())
}

fn fragment(n: &NodeAst, id: String) -> NodeAst {
    let props = n
        .props
        .iter()
        .filter(|p| {
            matches!(
                p.key.as_str(),
                "fill"
                    | "language"
                    | "direction"
                    | "text-align"
                    | "text-transform"
                    | "letter-spacing"
                    | "text-decoration"
                    | "line-height"
                    | "overflow"
            ) || p.key.starts_with("font-")
        })
        .cloned()
        .collect();
    NodeAst {
        kind: "text".into(),
        id,
        props,
        children: vec![],
    }
}
fn finish_group(n: &mut NodeAst, w: f64, h: f64, used: f64) {
    if auto(n) || h == 0. {
        resize(n, w, used)
    }
    n.kind = "group".into();
    n.props.retain(|p| {
        !matches!(
            p.key.as_str(),
            "@auto" | "content" | "columns" | "column-gap" | "fill"
        )
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::parse_document;
    fn compile(body: &str) -> Result<DocumentAst, String> {
        parse_document(&format!(
            "@version 0.8; document d {{ page p {{ {body} }} }}"
        ))
    }
    #[test]
    fn fit_text_after_placement() {
        let doc = compile(
            r#"group g { size:60mm 30mm; layout:grid; areas:"title" "fixed";
            text title {font-size:44pt; fit-text:10pt 1; content:"OPEN STUDIOS"; overflow:error;}
            text fixed {font-size:14pt; fit-text:10pt; content:"Hi";}
        }"#,
        )
        .unwrap();
        let nodes = &doc.pages[0].layers[0].nodes[0].children;
        assert_eq!(get(&nodes[0].props, "@lines"), Some("OPEN STUDIOS"));
        let size = metrics(&nodes[0]).unwrap().0;
        assert!((length("10pt").unwrap()..length("44pt").unwrap()).contains(&size));
        assert_eq!(metrics(&nodes[1]).unwrap().0, length("14pt").unwrap());
        let doc =
            compile("text t {size:80mm 12mm; font-size:32pt; fit-text:8pt; content:\"A\nB\";}")
                .unwrap();
        let size = metrics(&doc.pages[0].layers[0].nodes[0]).unwrap().0;
        assert!((size - 4.8).abs() < 0.004);
    }

    #[test]
    fn fit_text_limits() {
        for value in [
            "0pt",
            "25pt",
            "8mm",
            "9pt 0",
            "9pt 1.5",
            "9pt 2 3",
            "9pt; columns: 2",
        ] {
            assert!(compile(&format!(r#"text t {{size:80mm 30mm; content:"Hello"; font-size:24pt; fit-text:{value};}}"#)).is_err(), "{value}");
        }
        assert!(compile(
            r#"text t {size:12mm 2mm; content:"Hello"; font-size:24pt; fit-text:10pt;}"#
        )
        .unwrap_err()
        .contains("cannot fit at"));
    }

    #[test]
    fn generated_footnote_frames_only_on_pages_with_notes() {
        let doc = compile("text t {size:90mm 8mm; baseline-grid:8mm; paginate:true; span a {content:\"First\u{2028}Middle\u{2028}Last\";footnote:\"Final.\";}} text notes {size:90mm 20mm;footnotes:true;}").unwrap();
        assert_eq!(doc.pages.len(), 3);
        assert_eq!(doc.pages[1].layers[0].nodes.len(), 1);
        assert_eq!(content(&doc.pages[2].layers[0].nodes[1]), "[1] Final.");
    }

    #[test]
    fn styled_notes_recompose_and_validate_collectors() {
        let spans = (1..=11)
            .map(|i| format!(r#"span s{i} {{content:"A ";footnote:"N{i}";}}"#))
            .collect::<String>();
        let story = format!("text t {{size:110mm 40mm; font-size:10pt; {spans}}}");
        let notes = "text notes {size:110mm 60mm; font-size:9pt;footnotes:true;}";
        let source = format!("{story}{notes}");
        let doc = compile(&source).unwrap();
        let nodes = &doc.pages[0].layers[0].nodes;
        assert_eq!(content(nodes[0].children.last().unwrap()), "A\u{a0}[11]");
        assert!(content(&nodes[1]).ends_with("[11] N11"));
        assert!(compile(&story).is_err());
        assert!(compile(&source.replace("\"N1\"", "\"\"")).is_err());
        assert!(compile(&format!("{source}text extra {{footnotes:true;}}")).is_err());
    }

    #[test]
    fn styled_exclusion_checks_the_tallest_run() {
        let text = r#"text t {size:90mm 40mm; font-size:10pt; wrap-around:s; wrap-gap:1mm;
            span a {content:"One ";} span b {font-size:24pt;content:"Two";}}"#;
        let doc = compile(&format!("{text}rect s {{at:0mm 7mm;size:15mm 12mm;}}")).unwrap();
        let runs = &doc.pages[0].layers[0].nodes[0].children;
        assert_eq!(pair(&runs[0].props, "at").unwrap().unwrap()[0], 16.);
        for bad in [
            "",
            "rect s {size:90mm 40mm;}",
            "rect s {size:20mm 20mm;rotate:45deg;}",
            "text s {}",
        ] {
            assert!(compile(&format!("{text}{bad}")).is_err());
        }
        assert!(compile(&text.replace("wrap-around:s;", "")).is_err());
    }

    #[test]
    fn styled_rtl_exclusions_are_column_relative() {
        let doc = compile(
            "text t {size:90mm 14mm; columns:2; column-gap:10mm; baseline-grid:7mm;
            wrap-around:box; direction:rtl; span a {content:\"אב\u{2028}גד\u{2028}הו\";}}
            rect box {at:78mm 0mm; size:12mm 7mm;}",
        )
        .unwrap();
        let runs = &doc.pages[0].layers[0].nodes[0].children;
        assert_eq!(runs.len(), 3);
        for (run, edge) in runs.iter().zip([78., 90., 40.]) {
            let x = pair(&run.props, "at").unwrap().unwrap()[0];
            assert!((x + dimensions(run).unwrap()[0] - edge).abs() < 1e-6);
        }
    }

    #[test]
    fn styled_links_keep_short_paragraphs_and_validate_targets() {
        let story = r#"text a {size:60mm 18mm; baseline-grid:9mm; next-frame:b;
            orphans:2; widows:2; span lead {content:"One Two Three";}}"#;
        let target = "text b {width:80mm; height:auto;}";
        let doc = compile(&format!("{story}{target}")).unwrap();
        let frames = &doc.pages[0].layers[0].nodes;
        assert!(frames[0].children.is_empty());
        assert_eq!(frames[1].children.len(), 3);
        assert_eq!(dimensions(&frames[1]).unwrap()[1], 27.);
        for bad in [
            "",
            r#"text b {content:"busy";}"#,
            "text b {size:60mm 10mm; overflow:error;}",
            "text b {size:50mm 18mm;next-frame:a;}",
        ] {
            assert!(compile(&format!("{story}{bad}")).is_err());
        }
        assert!(compile(&format!("{}{target}", story.replace("18mm", "1mm"))).is_err());
    }

    #[test]
    fn styled_pagination_respects_minima() {
        let story = r#"text story {size:60mm 18mm; baseline-grid:9mm; paginate:true;
            orphans:2;widows:2;span lead {content:"One Two Three";}}"#;
        assert!(compile(story).unwrap_err().contains("minima"));
        let doc = compile(&story.replace("Three", "Three\u{2028}Four")).unwrap();
        assert_eq!(doc.pages.len(), 2);
        let runs = &doc.pages[1].layers[0].nodes[0].children;
        assert_eq!(
            runs.iter().map(content).collect::<Vec<_>>(),
            ["Three", "Four"]
        );
    }

    #[test]
    fn paginate_preserves_unicode_and_rejects_impossible_frames() {
        let doc = compile(
            "text story {size:90mm 6mm;paginate:true;content:\"Été 東京\nمرحبا\nΚαλημέρα\";}",
        )
        .unwrap();
        let parts: Vec<_> = doc
            .pages
            .iter()
            .map(|p| content(&p.layers[0].nodes[0]))
            .collect();
        assert_eq!(parts, ["Été 東京", "مرحبا", "Καλημέρα"]);
        for fields in [
            "size:20mm 1mm;",
            "size:20mm 10mm;next-frame:b;",
            "width:20mm;height:auto;",
            "size:20mm 6mm;orphans:2;content:\"Many words in a small frame\";",
        ] {
            assert!(compile(&format!("text story {{paginate:true;{fields}}}")).is_err());
        }
    }

    #[test]
    fn direction_and_column_order() {
        let doc = compile(
            r#"
            text story {size:80mm 60mm; columns:2; column-gap:4mm; direction:rtl; content:"שלום
עולם";}
            text label {size:90mm 10mm; text-align:end; content:"123 مرحبا";}
        "#,
        )
        .unwrap();
        let nodes = &doc.pages[0].layers[0].nodes;
        let cols = &nodes[0].children;
        assert_eq!(cols.len(), 2);
        assert_eq!(get(&cols[0].props, "at"), Some("42mm 0mm"));
        assert_eq!(get(&cols[1].props, "at"), Some("0mm 0mm"));
        assert_eq!(get(&nodes[1].props, "text-align"), Some("left"));
        assert!(compile("text t {direction:row;}").is_err());
        assert!(!crate::is_rtl("auto", "\u{2067}שלום\u{2069} EN"));
    }

    #[test]
    fn discretionary_breaks_preserve_reading_text() {
        let doc =
            compile("text t { size:14mm 35mm; baseline-grid:6mm; content:\"sea\u{ad}shore\"; }")
                .unwrap();
        let n = &doc.pages[0].layers[0].nodes[0];
        assert_eq!(get(&n.props, "@reading"), Some("seashore"));
        assert_eq!(
            n.children.iter().map(content).collect::<Vec<_>>(),
            ["sea-", "shore"]
        );
    }

    #[test]
    fn styled_hyphenation_preserves_context_and_manual_overrides() {
        let doc = compile(
            r#"text t {size:60mm 35mm; hyphens:auto;
            span a {content:"hyph";} span b {content:"enation";}}"#,
        )
        .unwrap();
        let runs = &doc.pages[0].layers[0].nodes[0].children;
        assert_eq!(runs.len(), 2);
        assert!(runs
            .iter()
            .all(|r| get(&r.props, "@shape-text") == Some("hyphenation")));
        let doc = compile(
            "text t {size:14mm 35mm; hyphens:auto;
            span x {language:\"en\"; content:\"sea\u{ad}shore\";}}",
        )
        .unwrap();
        let runs = &doc.pages[0].layers[0].nodes[0].children;
        assert_eq!(content(&runs[0]), "sea-");
        assert_eq!(get(&runs[0].props, "@reading"), Some("sea"));
        assert_eq!(get(&runs[0].props, "@discretionary-hyphen"), Some("true"));
        assert!(compile(
            r#"text t {size:60mm 35mm; hyphens:auto;
            span a {language:"zz"; content:"abc";}}"#
        )
        .is_err());
    }

    #[test]
    fn reject_invalid_paragraph_settings() {
        for setting in [
            "baseline-grid:0mm",
            "first-line-indent:60mm",
            "hanging-indent:60mm",
            "wrap-around:unknown",
            "wrap-gap:1mm",
            "paragraph-gap:-1mm",
            "text-align:justify;paginate:true",
        ] {
            assert!(compile(&format!(
                "text a {{size:60mm 20mm;content:\"test\";{setting};}}"
            ))
            .is_err());
        }
    }

    #[test]
    fn merged_headers_repeat_and_spans_cannot_hide_cells() {
        let table = |span: &str| {
            compile(&format!(
                r#"table t {{ size:90mm 45mm; rows-per-page:2;
            rows:"Site|
A|1
|2
B|3"; merge-cells:"{span}"; }}"#
            ))
        };
        let d = table("1 1 1 2; 2 1 2 1").unwrap();
        assert_eq!(d.pages.len(), 2);
        for p in d.pages {
            let header = &p.layers[0].nodes[0].children[0];
            assert_eq!(dimensions(header).unwrap(), [90., 15.]);
        }
        for bad in [
            "1 1 2 1",
            "2 1 1 2",
            "3 1 2 1",
            "1 1 1 3",
            "1 1 1 2;1 1 1 2",
            "0 1 2 1",
        ] {
            assert!(table(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn reject_invalid_threads() {
        for other in [
            "",
            "text b {content:\"busy\";}",
            "text b {next-frame:a;size:20mm 10mm;}",
            "text b {} text c {size:20mm 10mm;next-frame:b;}",
        ] {
            assert!(compile(&format!("text a {{size:20mm 10mm;next-frame:b;}} {other}")).is_err());
        }
        for fields in [
            "size:20mm 1mm;",
            "width:20mm;height:auto;",
            "size:20mm 20mm;columns:2;",
        ] {
            assert!(compile(&format!("text a {{{fields}next-frame:b;}} text b {{}}")).is_err());
        }
    }
    #[test]
    fn paragraph_minima_respect_utf8_boundaries() {
        let text = "É\n南 北 東 西";
        let layout = Layout {
            anchors: Default::default(),
            starts: vec![0, 3, 7, 11, 15],
            missing_glyphs: 0,
            width: 1.,
        };
        assert_eq!(layout.split(text, 0, 4, 2, 2), 11);
        assert_eq!(layout.split(text, 0, 2, 2, 1), 3);
        assert_eq!(layout.split(text, 0, 4, 3, 2), 3);
        assert_eq!(layout.split(text, 0, 1, 3, 2), 3);
        assert!(compile("text a {size:20mm 10mm;widows:0;next-frame:b;} text b {}").is_err());
        assert!(compile("text a {orphans:2;}").is_err());
    }

    #[test]
    fn preserve_unicode_and_paragraphs() {
        let doc=compile("text a {size:90mm 6mm;content:\"Été 東京\nمرحبا\nΚαλημέρα\";next-frame:b;} text b {width:90mm;height:auto;}").unwrap();
        let nodes = &doc.pages[0].layers[0].nodes;
        assert_eq!(content(&nodes[0]), "Été 東京");
        assert_eq!(content(&nodes[1]), "مرحبا\nΚαλημέρα");
        assert_eq!(
            dimensions(&nodes[1]).unwrap()[1],
            metrics(&nodes[1]).unwrap().1 * 2.
        );
    }
    #[test]
    fn remeasure_after_shrink() {
        let doc=compile("group g {size:30mm 90mm;layout:flex;align:center;text story {width:90mm;height:auto;content:\"Words in a very narrow frame that should wrap.\";}}").unwrap();
        let child = &doc.pages[0].layers[0].nodes[0].children[0];
        let [w, h] = dimensions(child).unwrap();
        assert_eq!(w, 30.);
        assert!(h > metrics(child).unwrap().1);
        assert_eq!(
            pair(&child.props, "at").unwrap().unwrap()[1],
            (90. - h) / 2.
        );
    }
}
