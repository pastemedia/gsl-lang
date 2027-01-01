use super::{NodeAst, Prop};
use std::collections::{HashMap, HashSet};

use crate::length_mm as length;

struct Frames<'a> {
    props: HashMap<&'a str, HashMap<&'a str, &'a str>>,
    active: HashSet<String>,
    cache: HashMap<String, f64>,
}

impl Frames<'_> {
    fn get(&mut self, id: &str, field: &str) -> Result<f64, String> {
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
                        length(raw)?
                    }
                } else if let Some(raw) = f.get(pair) {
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

pub(super) fn resolve(nodes: &mut [NodeAst]) -> Result<(), String> {
    if !nodes.iter().any(|n| {
        n.props
            .iter()
            .any(|p| matches!(p.key.as_str(), "left" | "top" | "width" | "height"))
    }) {
        return Ok(());
    }
    let mut frames = Frames {
        props: nodes
            .iter()
            .map(|n| {
                (
                    n.id.as_str(),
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
    let mut updates = vec![];
    for (i, node) in nodes.iter().enumerate() {
        for (pair, a, b) in [("at", "left", "top"), ("size", "width", "height")] {
            let f = &frames.props[node.id.as_str()];
            if !f.contains_key(a) && !f.contains_key(b) {
                continue;
            }
            if !matches!(node.kind.as_str(), "rect" | "group" | "text" | "image") {
                return Err(format!("Unsupported frame on {}", node.kind));
            }
            let unbounded = b == "height" && node.kind == "text" && !f.contains_key(b);
            let x = frames.get(&node.id, a)?;
            let y = if unbounded {
                0.
            } else {
                frames.get(&node.id, b)?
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
    for (i, a, b, p) in updates {
        nodes[i].props.retain(|v| v.key != a && v.key != b);
        nodes[i].props.push(p);
    }
    Ok(())
}
