use super::{math, NodeAst, Prop};
use std::collections::{HashMap, HashSet};

use crate::length_mm as length;

struct Frames<'a> {
    ctx: Option<math::Context>,
    props: HashMap<&'a str, HashMap<&'a str, &'a str>>,
    active: HashSet<String>,
    cache: HashMap<String, f64>,
}

impl Frames<'_> {
    fn rewrite(&mut self, raw: &str) -> Result<String, String> {
        match self.ctx {
            Some(ctx) => math::rewrite(raw, ctx, |name, axis| self.get(name, axis)),
            None => Ok(raw.into()),
        }
    }
    fn get(&mut self, id: &str, field: &str) -> Result<f64, String> {
        if id == "parent" && !self.props.contains_key(id) {
            if let Some([w, h]) = self.ctx.and_then(|c| c.parent) {
                return match field {
                    "width" | "right" => Ok(w),
                    "height" | "bottom" => Ok(h),
                    "left" | "top" => Ok(0.),
                    _ => Err(format!("Unknown parent field {field}")),
                };
            }
        }
        let key = format!("{id}.{field}");
        if let Some(v) = self.cache.get(&key) {
            return Ok(*v);
        }
        if self.active.len() > 256 || !self.active.insert(key.clone()) {
            return Err(format!("Cyclic or deeply nested frame {key}"));
        }
        let f = self
            .props
            .get(id)
            .ok_or_else(|| format!("Unknown sibling {id}"))?;
        let value = match field {
            "right" => self.get(id, "left")? + self.get(id, "width")?,
            "bottom" => self.get(id, "top")? + self.get(id, "height")?,
            "left" | "top" | "width" | "height" => {
                let pos = matches!(field, "left" | "top");
                let pair = if pos { "at" } else { "size" };
                if let Some(raw) = f.get(field) {
                    if f.contains_key(pair) {
                        return Err(format!("Conflicting {pair} and {field}"));
                    }
                    let raw = self.rewrite(raw)?;
                    let vals: Vec<_> = raw.split_whitespace().collect();
                    let first = vals.first().ok_or("Empty constraint")?;
                    if let Some((name, axis)) = first.split_once('.').filter(|(name, _)| {
                        !name
                            .chars()
                            .all(|c| c.is_ascii_digit() || matches!(c, '+' | '-'))
                    }) {
                        let offset = match &vals[1..] {
                            [] => 0.,
                            [num] if num.starts_with(['+', '-']) => length(num)?,
                            ["+", num] => length(num)?,
                            ["-", num] => -length(num)?,
                            _ => return Err(format!("Invalid offset {raw}")),
                        };
                        self.get(name, axis)? + offset
                    } else {
                        length(&raw)?
                    }
                } else if let Some(raw) = f.get(pair) {
                    let raw = self.rewrite(raw)?;
                    let vals: Vec<_> = raw.split_whitespace().collect();
                    if vals.len() != 2 {
                        return Err(format!("Invalid {pair}"));
                    }
                    length(vals[usize::from(matches!(field, "top" | "height"))])?
                } else if pos {
                    0.
                } else {
                    return Err(format!("Undefined dimension {key}"));
                }
            }
            _ => return Err(format!("Unknown frame field {key}")),
        };
        if !value.is_finite() || (matches!(field, "width" | "height") && value < 0.) {
            return Err(format!("Invalid dimension {key}"));
        }
        self.active.remove(&key);
        self.cache.insert(key, value);
        Ok(value)
    }
}

pub(super) fn resolve(nodes: &mut [NodeAst], ctx: Option<math::Context>) -> Result<(), String> {
    if ctx.is_none()
        && !nodes.iter().any(|n| {
            n.props
                .iter()
                .any(|p| matches!(p.key.as_str(), "left" | "top" | "width" | "height"))
        })
    {
        return Ok(());
    }
    // Anonymous siblings have no source identifier. Give each a private cache key
    // so resolving one frame cannot overwrite another.
    let keys: Vec<_> = nodes
        .iter()
        .enumerate()
        .map(|(i, n)| {
            if n.id.is_empty() {
                format!("\0{i}")
            } else {
                n.id.clone()
            }
        })
        .collect();
    let mut frames = Frames {
        ctx,
        props: nodes
            .iter()
            .zip(&keys)
            .map(|(n, key)| {
                (
                    key.as_str(),
                    n.props
                        .iter()
                        .map(|p| (p.key.as_str(), p.value.as_str()))
                        .collect(),
                )
            })
            .collect(),
        active: HashSet::new(),
        cache: HashMap::new(),
    };
    let mut automatic = vec![];
    let mut updates = vec![];
    for (i, node) in nodes.iter().enumerate() {
        for (pair, a, b) in [("at", "left", "top"), ("size", "width", "height")] {
            let f = &frames.props[keys[i].as_str()];
            if !f.contains_key(a) && !f.contains_key(b) {
                continue;
            }
            if !matches!(node.kind.as_str(), "rect" | "group" | "text" | "image") {
                return Err(format!("Unsupported frame on {}", node.kind));
            }
            let auto =
                ctx.is_some() && b == "height" && node.kind == "text" && f.get(b) == Some(&"auto");
            let unbounded = b == "height" && node.kind == "text" && (!f.contains_key(b) || auto);
            if auto {
                automatic.push(i);
            }
            let x = frames.get(&keys[i], a)?;
            let y = if unbounded {
                0.
            } else {
                frames.get(&keys[i], b)?
            };
            updates.push((
                i,
                a,
                b,
                Prop {
                    key: pair.into(),
                    value: format!("{x}mm {y}mm"),
                },
            ));
        }
    }
    if ctx.is_some() {
        let values = nodes
            .iter()
            .flat_map(|n| &n.props)
            // Literal batch fields can contain quotes and expression syntax.
            .map(|p| match p.key.as_str() {
                "content" | "data" | "src" => Ok(p.value.clone()),
                _ => frames.rewrite(&p.value),
            })
            .collect::<Result<Vec<_>, _>>()?;
        for (p, value) in nodes.iter_mut().flat_map(|n| &mut n.props).zip(values) {
            p.value = value;
        }
    }
    for i in automatic {
        nodes[i].props.push(Prop {
            key: "@auto".into(),
            value: "true".into(),
        })
    }
    for (i, a, b, p) in updates {
        nodes[i].props.retain(|v| v.key != a && v.key != b);
        nodes[i].props.push(p);
    }
    Ok(())
}
