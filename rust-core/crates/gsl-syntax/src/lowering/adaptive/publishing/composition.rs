//! Compose plain fixed frames around a sibling exclusion and offset final pages.
use super::*;

fn nonnegative(raw: &str) -> Result<f64, String> {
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

struct Shape {
    x: f64,
    y: f64,
    rx: f64,
    ry: f64,
    oval: bool,
}

impl Shape {
    fn new(shape: &NodeAst, frame: &NodeAst) -> Result<Self, String> {
        if get(&shape.props, "rotate").is_some() {
            return Err("Rotated wrap shape".into());
        }
        let [x, y] = pair(&shape.props, "at")?.unwrap_or_default();
        let [fx, fy] = pair(&frame.props, "at")?.unwrap_or_default();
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
            oval: matches!(shape.kind.as_str(), "circle" | "ellipse"),
        })
    }

    fn interval(&self, y: f64, step: f64, gap: f64, w: f64) -> (f64, f64) {
        let d = 0f64.max(y - self.y - gap).max(self.y - y - step - gap);
        if d >= self.ry {
            return (0., w);
        }
        let rx = if self.oval {
            self.rx * (1. - (d / self.ry).powi(2)).sqrt()
        } else {
            self.rx
        };
        let left = w.min(self.x - rx - gap);
        let right = 0f64.max(self.x + rx + gap);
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
            if prop("text-align") != Some("justify")
                && ![
                    "baseline-grid",
                    "paragraph-gap",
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
        let mut paragraph = value("paragraph-gap")?;
        let step = if get(&n.props, "baseline-grid").is_some() {
            value("baseline-grid")?
        } else {
            normal
        };
        if step < em || indent >= w || h <= 0. {
            return Err("Invalid paragraph frame, indent or grid".into());
        }
        if get(&n.props, "baseline-grid").is_some() {
            paragraph = (paragraph / step - 1e-9).ceil() * step;
        }
        let align = get(&n.props, "text-align").unwrap_or("left").to_owned();
        let text = transformed(n);
        let space = self.layout(n, " ", 0.)?.width;
        let mut y = 0.;
        let mut cache = HashMap::new();
        for para in text.split('\n') {
            let mut words: Vec<_> = para.split_whitespace().map(str::to_owned).collect();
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
                    .map_or((0., w), |s| s.interval(y, step, gap, w));
                let inset = if start == 0 { indent } else { 0. };
                x += inset;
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
                        _ => 0.,
                    };
                for j in start..end {
                    if n.children.len() >= 50000 {
                        return Err("Too many paragraph fragments".into());
                    }
                    let mut child = fragment(n, format!("{}__run{}", n.id, n.children.len() + 1));
                    let width = if justify { widths[j] } else { available };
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
                        ("text-align", "left".into()),
                        ("overflow", "visible".into()),
                    ] {
                        set(&mut child.props, key, val);
                    }
                    n.children.push(child);
                    if !justify {
                        break;
                    }
                    x += width + space + extra;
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
