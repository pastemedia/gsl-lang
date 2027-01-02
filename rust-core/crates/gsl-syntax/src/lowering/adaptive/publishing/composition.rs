//! Compose plain fixed frames around a sibling exclusion and offset final pages.
use super::*;
use unicode_bidi::{BidiInfo, Level};

// Assign visual positions without changing the source order of tagged runs.
fn visual_words(words: &[String], rtl: bool) -> Vec<usize> {
    let line = words.join(" ");
    let bidi = BidiInfo::new(&line, Some(if rtl { Level::rtl() } else { Level::ltr() }));
    let mut pos = 0;
    let levels: Vec<_> = words
        .iter()
        .map(|word| {
            let level = bidi.levels[pos];
            pos += word.len() + 1;
            level
        })
        .collect();
    BidiInfo::reorder_visual(&levels)
}

pub(super) fn nonnegative(raw: &str) -> Result<f64, String> {
    let v = length(raw)?;
    if v.is_finite() && v >= 0. {
        Ok(v)
    } else {
        Err("Expected nonnegative length".into())
    }
}

pub(super) fn binding(doc: &mut DocumentAst) -> Result<(), String> {
    let Some(raw) = get(&doc.props, "binding-offset") else {
        return Ok(());
    };
    let offset = nonnegative(raw)?;
    for (i, page) in doc.pages.iter_mut().enumerate() {
        let dx = if i % 2 == 0 { offset } else { -offset };
        for node in page.layers.iter_mut().flat_map(|l| &mut l.nodes) {
            for key in ["at", "to"] {
                if key == "to" && node.kind != "line" {
                    continue;
                }
                let [x, y] = pair(&node.props, key)?.unwrap_or_default();
                set(&mut node.props, key, format!("{}mm {y}mm", x + dx));
            }
        }
    }
    Ok(())
}

pub(super) struct Exclusion {
    shape: Shape,
    gap: f64,
}
impl Exclusion {
    pub(super) fn interval(&self, offset: f64, width: f64, y: f64, step: f64) -> (f64, f64) {
        self.shape.interval(y, step, self.gap, width, offset)
    }
}

struct Shape {
    x: f64,
    y: f64,
    rx: f64,
    ry: f64,
    oval: bool,
    contours: Vec<Vec<[f64; 2]>>,
}

impl Shape {
    fn transpose(&mut self) {
        std::mem::swap(&mut self.x, &mut self.y);
        std::mem::swap(&mut self.rx, &mut self.ry);
        for point in self.contours.iter_mut().flatten() {
            point.swap(0, 1);
        }
    }

    fn new(shape: &NodeAst, frame: &NodeAst) -> Result<Self, String> {
        if get(&shape.props, "rotate").is_some() {
            return Err("Rotated wrap shape".into());
        }
        let [x, y] = pair(&shape.props, "at")?.unwrap_or_default();
        let [fx, fy] = pair(&frame.props, "at")?.unwrap_or_default();
        if shape.kind == "path" {
            let mut contours = super::super::vector::contours(shape)?;
            if contours.iter().map(Vec::len).sum::<usize>() > 100000 {
                return Err("Excessive wrap path".into());
            }
            for [x, y] in contours.iter_mut().flatten() {
                *x -= fx;
                *y -= fy;
            }
            return Ok(Self {
                x: 0.,
                y: 0.,
                rx: 0.,
                ry: 0.,
                oval: false,
                contours,
            });
        }
        let (x, y, rx, ry) = match shape.kind.as_str() {
            "circle" => {
                let r = length(get(&shape.props, "radius").ok_or("Missing radius")?)?;
                (x, y, r, r)
            }
            "ellipse" | "rect" | "image" => {
                let [w, h] = dimensions(shape)?;
                (x + w / 2., y + h / 2., w / 2., h / 2.)
            }
            _ => return Err("Unsupported wrap shape".into()),
        };
        if rx <= 0. || ry <= 0. {
            return Err("Empty wrap shape".into());
        }
        Ok(Self {
            x: x - fx,
            y: y - fy,
            rx,
            ry,
            contours: vec![],
            oval: matches!(shape.kind.as_str(), "circle" | "ellipse"),
        })
    }

    fn interval(&self, y: f64, step: f64, gap: f64, w: f64, offset: f64) -> (f64, f64) {
        if !self.contours.is_empty() {
            return path_interval(&self.contours, y, step, gap + 0.01, w, offset);
        }
        let d = 0f64.max(y - self.y - gap).max(self.y - y - step - gap);
        if d >= self.ry {
            return (0., w);
        }
        let rx = if self.oval {
            self.rx * (1. - (d / self.ry).powi(2)).sqrt()
        } else {
            self.rx
        };
        let left = w.min(self.x - offset - rx - gap);
        let right = 0f64.max(self.x - offset + rx + gap);
        if left >= w - right {
            (0., left)
        } else {
            (right, w - right)
        }
    }
}

impl Composer {
    pub(super) fn paragraphs(&mut self, doc: &mut DocumentAst) -> Result<(), String> {
        for layer in doc.pages.iter_mut().flat_map(|p| &mut p.layers) {
            self.siblings(&mut layer.nodes)?;
        }
        Ok(())
    }

    fn siblings(&mut self, nodes: &mut [NodeAst]) -> Result<(), String> {
        for i in 0..nodes.len() {
            let n = &nodes[i];
            let prop = |key| get(&n.props, key);
            if n.kind == "text" && !n.children.is_empty() {
                // The frame may precede its artwork. All sibling geometry is now resolved.
                if let Some(target) = prop("wrap-around") {
                    let mut shape = Shape::new(
                        nodes
                            .iter()
                            .find(|s| s.id == target)
                            .ok_or("Unknown wrap shape")?,
                        n,
                    )?;
                    let gap = nonnegative(prop("wrap-gap").unwrap_or("0mm"))?;
                    let grid = prop("@grid-mode").map(str::to_owned);
                    if matches!(grid.as_deref(), Some("vertical-rl" | "vertical-lr")) {
                        shape.transpose();
                    }
                    self.exclusions
                        .insert(n.id.clone(), Exclusion { shape, gap });
                    if prop("next-frame").is_none() {
                        if let Some(mode) = grid {
                            self.compose_grid(&mut nodes[i], &mode, &mut [])?;
                        } else {
                            self.inline(&mut nodes[i], &mut [])?;
                        }
                    }
                } else if prop("wrap-gap").is_some() {
                    return Err("wrap-gap needs wrap-around".into());
                }
                continue;
            }
            if prop("text-align") != Some("justify")
                && ![
                    "hyphens",
                    "baseline-grid",
                    "paragraph-gap",
                    "hanging-indent",
                    "first-line-indent",
                    "wrap-around",
                    "wrap-gap",
                ]
                .iter()
                .any(|k| prop(k).is_some())
            {
                self.siblings(&mut nodes[i].children)?;
                continue;
            }
            if n.kind != "text"
                || auto(n)
                || [
                    "rotate",
                    "paginate",
                    "next-frame",
                    "columns",
                    "href",
                    "heading-level",
                    "page-number",
                    "page-ref",
                    "title-ref",
                    "toc",
                    "footnote",
                    "@plain-note",
                    "@page-notes",
                    "endnote",
                    "cite",
                    "index-list",
                    "bibliography",
                ]
                .iter()
                .any(|k| prop(k).is_some())
            {
                return Err("Paragraph composition requires a plain fixed text frame".into());
            }
            let shape = if let Some(target) = prop("wrap-around") {
                Some(Shape::new(
                    nodes
                        .iter()
                        .find(|s| s.id == target)
                        .ok_or("Unknown wrap shape")?,
                    n,
                )?)
            } else if prop("wrap-gap").is_some() {
                return Err("wrap-gap needs wrap-around".into());
            } else {
                None
            };
            self.paragraph(&mut nodes[i], shape)?;
        }
        Ok(())
    }

    fn paragraph(&mut self, n: &mut NodeAst, shape: Option<Shape>) -> Result<(), String> {
        let [w, h] = dimensions(n)?;
        let (em, normal) = metrics(n)?;
        let value = |key| nonnegative(get(&n.props, key).unwrap_or("0mm"));
        let gap = value("wrap-gap")?;
        let indent = value("first-line-indent")?;
        let hanging = value("hanging-indent")?;
        let mut paragraph = value("paragraph-gap")?;
        let step = if get(&n.props, "baseline-grid").is_some() {
            value("baseline-grid")?
        } else {
            normal
        };
        if step < em || indent.max(hanging) >= w || h <= 0. {
            return Err("Invalid paragraph frame, indent or grid".into());
        }
        if get(&n.props, "baseline-grid").is_some() {
            paragraph = (paragraph / step - 1e-9).ceil() * step;
        }
        let align = get(&n.props, "text-align").unwrap_or("start").to_owned();
        let automatic = match get(&n.props, "hyphens") {
            Some("auto") => true,
            Some("manual") | None => false,
            _ => return Err("Expected hyphens: auto or manual".into()),
        };
        let dictionary = if automatic {
            Some(hyphenation::dictionary(
                get(&n.props, "language")
                    .map(crate::string_content)
                    .unwrap_or("en-US"),
            )?)
        } else {
            None
        };
        let text = transformed(n);
        let space = self.layout(n, " ", 0.)?.width;
        let mut y = 0.;
        let mut cache = HashMap::new();
        for para in text.split('\n') {
            let rtl = crate::is_rtl(get(&n.props, "direction").unwrap_or("auto"), para);
            let mut words: Vec<_> = para
                .split_whitespace()
                .map(|word| {
                    if let Some(dict) = dictionary {
                        dict.suggest(word)
                    } else {
                        word.to_owned()
                    }
                })
                .collect();
            let mut widths = vec![0.; words.len()];
            let mut start = 0;
            if words.is_empty() {
                y += step;
            }
            while start < words.len() {
                if y + step > h + 1e-7 || y / step > 50000. {
                    return Err(format!("Composed text exceeds frame {}", n.id));
                }
                let (mut x, mut available) = shape
                    .as_ref()
                    .map_or((0., w), |s| s.interval(y, step, gap, w, 0.));
                let inset = if start == 0 { indent } else { hanging };
                if !rtl {
                    x += inset;
                }
                available -= inset;
                let mut end = start;
                let mut used = 0.;
                while end < words.len() {
                    let clean = words[end].replace('\u{ad}', "");
                    let before = if end > start { space } else { 0. };
                    if !cache.contains_key(&clean) {
                        cache.insert(clean.clone(), self.layout(n, &clean, 0.)?.width);
                    }
                    widths[end] = cache[&clean];
                    let advance = widths[end] + before;
                    if used + advance > available + 1e-7 {
                        let word = words[end].clone();
                        for (position, _) in word.rmatch_indices('\u{ad}') {
                            let prefix = word[..position].replace('\u{ad}', "") + "-";
                            let suffix = &word[position + '\u{ad}'.len_utf8()..];
                            if prefix == "-" || suffix.is_empty() {
                                continue;
                            }
                            let width = self.layout(n, &prefix, 0.)?.width;
                            if used + before + width <= available {
                                words[end] = prefix;
                                words.insert(end + 1, suffix.to_owned());
                                widths[end] = width;
                                widths.insert(end + 1, 0.);
                                used += before + width;
                                end += 1;
                                break;
                            }
                        }
                        break;
                    }
                    words[end] = clean;
                    used += advance;
                    end += 1;
                }
                if end == start {
                    if available >= w - inset - 1e-7 {
                        return Err("Word wider than the text frame".into());
                    }
                    y += step;
                    continue;
                }
                let justify = align == "justify" && end < words.len() && end - start > 1;
                let extra = if justify {
                    (available - used) / (end - start - 1) as f64
                } else {
                    0.
                };
                x += (available - used)
                    * match align.as_str() {
                        "center" => 0.5,
                        "right" => 1.,
                        "start" | "justify" if rtl && !justify => 1.,
                        "end" if !rtl => 1.,
                        _ => 0.,
                    };
                let mut positions = vec![x; end - start];
                if justify {
                    for index in visual_words(&words[start..end], rtl) {
                        positions[index] = x;
                        x += widths[start + index] + space + extra;
                    }
                }
                for j in start..end {
                    let x = positions[j - start];
                    if n.children.len() >= 50000 {
                        return Err("Too many paragraph fragments".into());
                    }
                    let mut child = fragment(n, format!("{}__run{}", n.id, n.children.len() + 1));
                    let width = if justify { widths[j] } else { used };
                    let word = if justify {
                        words[j].to_owned()
                    } else {
                        words[start..end].join(" ")
                    };
                    resize(&mut child, width, step);
                    child.props.retain(|p| p.key != "text-transform");
                    for (key, val) in [
                        ("at", format!("{x}mm {y}mm")),
                        ("line-height", (step / em).to_string()),
                        ("content", format!("\"{word}\"")),
                        ("@composed-run", "true".into()),
                        ("direction", if rtl { "rtl" } else { "ltr" }.into()),
                        ("text-align", "left".into()),
                        ("overflow", "visible".into()),
                    ] {
                        set(&mut child.props, key, val);
                    }
                    n.children.push(child);
                    if !justify {
                        break;
                    }
                }
                y += step;
                start = end;
            }
            if y > h + 1e-7 {
                return Err("Paragraph exceeds its frame".into());
            }
            y += paragraph;
        }
        set(&mut n.props, "@reading", text.replace('\u{ad}', ""));
        finish_group(n, w, h, y);
        Ok(())
    }
}

// Project every clipped edge, including the implicit closing edge. A contour
// reserves the entire space between its outer intersections in the line band.
fn path_interval(
    contours: &[Vec<[f64; 2]>],
    y: f64,
    step: f64,
    gap: f64,
    w: f64,
    offset: f64,
) -> (f64, f64) {
    let (low, high) = (y - gap, y + step + gap);
    let mut blocked = vec![];
    for line in contours {
        let mut left = f64::INFINITY;
        let mut right = f64::NEG_INFINITY;
        let mut prev = line[line.len() - 1];
        for &point in line {
            let ([mut a, top], [mut b, bottom]) = if point[1] < prev[1] {
                (point, prev)
            } else {
                (prev, point)
            };
            prev = point;
            if bottom < low || top > high {
                continue;
            }
            if bottom > top {
                let slope = (b - a) / (bottom - top);
                a += (low - top).max(0.) * slope;
                b -= (bottom - high).max(0.) * slope;
            }
            left = left.min(a).min(b);
            right = right.max(a).max(b);
        }
        if left <= right {
            blocked.push((left - gap - offset, right + gap - offset));
        }
    }
    blocked.sort_by(|a, b| a.0.total_cmp(&b.0));
    blocked.push((w, w));
    let mut x = 0f64;
    let mut best = (0., 0.);
    for (left, right) in blocked {
        if left.min(w) - x > best.1 {
            best = (x, left.min(w) - x);
        }
        x = x.max(right);
    }
    best
}

#[cfg(test)]
mod tests {
    use super::path_interval;

    #[test]
    fn sloping_edge_uses_both_ends_of_line_band() {
        let triangle = vec![vec![[0., 0.], [60., 60.], [0., 60.]]];
        assert_eq!(path_interval(&triangle, 10., 5., 2., 100., 0.), (19., 81.));
        assert_eq!(path_interval(&triangle, 64., 5., 2., 100., 0.), (0., 100.));
    }

    #[test]
    fn separate_contours_leave_room_in_the_middle() {
        let contours = vec![
            vec![[0., 0.], [20., 0.], [20., 20.], [0., 20.]],
            vec![[70., 0.], [100., 0.], [100., 20.], [70., 20.]],
        ];
        assert_eq!(path_interval(&contours, 2., 5., 2., 100., 0.), (22., 46.));
    }
}
