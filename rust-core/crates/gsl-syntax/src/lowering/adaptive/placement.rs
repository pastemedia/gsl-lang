use super::{get, length, pair, set, Composer, NodeAst, Prop};

struct Item<'a> {
    node: &'a mut NodeAst,
    at: [f64; 2],
    size: [f64; 2],
}
struct BoxLayout<'a> {
    props: &'a [Prop],
    extent: [f64; 2],
    pad: f64,
    gap: f64,
}
pub(super) fn arrange(
    n: &mut NodeAst,
    mut extent: [f64; 2],
    composer: &mut Composer,
) -> Result<(), String> {
    let props = &n.props;
    if n.kind != "group" || get(props, "flow").is_some() {
        return Err("Layout requires a group without flow".into());
    }
    let pad = length(get(props, "padding").unwrap_or("0"))?;
    let gap = length(get(props, "gap").unwrap_or("0"))?;
    for v in &mut extent {
        *v -= 2. * pad;
    }
    if pad < 0. || gap < 0. || extent.iter().any(|v| *v < 0.) {
        return Err("Invalid layout spacing".into());
    }
    let layout = BoxLayout {
        props,
        extent,
        pad,
        gap,
    };
    let mut items = vec![];
    for node in &mut n.children {
        if get(&node.props, "visible") == Some("false") {
            continue;
        }
        let size = pair(&node.props, "size")?.unwrap_or_default();
        items.push(Item {
            node,
            size,
            at: [0.; 2],
        });
    }
    match get(props, "layout") {
        Some("grid") => layout.grid(&mut items, composer)?,
        Some("flex") => layout.flex(&mut items, composer)?,
        _ => return Err("Unknown layout".into()),
    }
    for item in items {
        for (key, [x, y]) in [("at", item.at), ("size", item.size)] {
            if !x.is_finite() || !y.is_finite() {
                return Err("Nonfinite layout".into());
            }
            set(&mut item.node.props, key, format!("{x}mm {y}mm"));
        }
    }
    Ok(())
}

fn tracks(raw: &str) -> Result<Vec<&str>, String> {
    let count = |s: &str| {
        s.parse::<usize>()
            .ok()
            .filter(|v| (1..=1024).contains(v))
            .ok_or("Invalid track count")
    };
    if raw.parse::<usize>().is_ok() {
        return Ok(vec!["1fr"; count(raw)?]);
    }
    let mut parts = raw.split_whitespace();
    let mut result = Vec::new();
    while let Some(part) = parts.next() {
        let (n, track) = if part == "repeat" {
            let (Some("("), Some(n), Some(","), Some(track), Some(")")) = (
                parts.next(),
                parts.next(),
                parts.next(),
                parts.next(),
                parts.next(),
            ) else {
                return Err("Invalid repeat".into());
            };
            (count(n)?, track)
        } else {
            (1, part)
        };
        if result.len() + n > 1024 {
            return Err("Too many tracks".into());
        }
        result.resize(result.len() + n, track);
    }
    if result.is_empty() {
        return Err("Empty track list".into());
    }
    Ok(result)
}
#[derive(Clone, Copy)]
struct Cell {
    start: [usize; 2],
    end: [usize; 2],
}

fn named_cells(raw: &str, items: &[Item]) -> Result<([usize; 2], Vec<Cell>), String> {
    use crate::TokenKind;
    let mut bounds = std::collections::BTreeMap::new();
    let mut dimensions = [0, 0];
    for token in crate::tokenize(raw)? {
        if token.kind == TokenKind::Eof {
            break;
        }
        let y = dimensions[1];
        if token.kind != TokenKind::String || y >= 1024 {
            return Err("Expected 1 to 1024 quoted area rows".into());
        }
        let row = token.lexeme.split_whitespace();
        let width = row.clone().count();
        if !(1..=1024).contains(&width) || (y > 0 && dimensions[0] != width) {
            return Err("Area rows must have equal widths from 1 to 1024".into());
        }
        dimensions = [width, y + 1];
        for (x, name) in row.enumerate() {
            if name == "." {
                continue;
            }
            let (cell, count) = bounds.entry(name.to_owned()).or_insert((
                Cell {
                    start: [x, y],
                    end: [x + 1, y + 1],
                },
                0usize,
            ));
            cell.start[0] = cell.start[0].min(x);
            cell.end = [cell.end[0].max(x + 1), y + 1];
            *count += 1;
        }
    }
    if dimensions[1] == 0 {
        return Err("Expected quoted area rows".into());
    }
    let mut cells = Vec::new();
    for item in items {
        let id = &item.node.id;
        let (cell, count) = bounds
            .remove(id)
            .ok_or_else(|| format!("Missing grid area for {id}"))?;
        if (cell.end[0] - cell.start[0]) * (cell.end[1] - cell.start[1]) != count {
            return Err(format!("Grid area {id} must be rectangular"));
        }
        cells.push(cell);
    }
    if let Some(name) = bounds.keys().next() {
        return Err(format!("Grid area {name} has no visible child"));
    }
    Ok((dimensions, cells))
}

impl BoxLayout<'_> {
    fn grid(&self, items: &mut [Item], composer: &mut Composer) -> Result<(), String> {
        let mut columns = get(self.props, "columns")
            .map(tracks)
            .transpose()?
            .unwrap_or_default();
        let mut rows = get(self.props, "rows")
            .map(tracks)
            .transpose()?
            .unwrap_or_default();
        let cells = if let Some(raw) = get(self.props, "areas") {
            let ([nx, ny], cells) = named_cells(raw, items)?;
            if columns.is_empty() {
                columns.resize(nx, "1fr");
            }
            if rows.is_empty() {
                rows.resize(ny, "1fr");
            }
            if columns.len() != nx || rows.len() != ny {
                return Err("Grid tracks must match area dimensions".into());
            }
            cells
        } else {
            if columns.is_empty() {
                columns.resize(2, "1fr");
            }
            let count = columns.len();
            rows.resize(rows.len().max(items.len().div_ceil(count)), "auto");
            (0..items.len())
                .map(|i| Cell {
                    start: [i % count, i / count],
                    end: [i % count + 1, i / count + 1],
                })
                .collect()
        };
        for (axis, spec) in [columns, rows].into_iter().enumerate() {
            let mut sizes = vec![0f64; spec.len()];
            for (i, item) in items.iter().enumerate() {
                let j = cells[i].start[axis];
                if cells[i].end[axis] == j + 1 {
                    sizes[j] = sizes[j].max(item.size[axis]);
                }
            }
            let mut weights = vec![0.; spec.len()];
            for (i, s) in spec.iter().enumerate() {
                if let Some(num) = s.strip_suffix("fr") {
                    weights[i] = num
                        .parse::<f64>()
                        .ok()
                        .filter(|x| x.is_finite() && *x > 0.)
                        .ok_or("Invalid fractional track")?;
                    sizes[i] = 0.;
                } else if *s != "auto" {
                    sizes[i] = length(s)?;
                    if sizes[i] < 0. {
                        return Err("Negative track".into());
                    }
                }
            }
            let total = weights.iter().sum::<f64>();
            let free = self.extent[axis]
                - self.gap * spec.len().saturating_sub(1) as f64
                - sizes.iter().sum::<f64>();
            if free < -1e-8 || (total > 0. && self.extent[axis] <= 0.) {
                return Err("Grid tracks exceed container".into());
            }
            let mut starts = vec![];
            let mut cursor = self.pad;
            for (size, weight) in sizes.iter_mut().zip(weights) {
                if weight > 0. {
                    *size = free.max(0.) * (weight / total)
                }
                starts.push(cursor);
                cursor += *size + self.gap;
            }
            for (i, item) in items.iter_mut().enumerate() {
                let j = cells[i].start[axis];
                item.at[axis] = starts[j];
                if item.size[axis] == 0. {
                    let end = cells[i].end[axis];
                    item.size[axis] =
                        sizes[j..end].iter().sum::<f64>() + self.gap * (end - j - 1) as f64
                }
                if axis == 0 {
                    composer.reflow(item.node, &mut item.size)?
                }
            }
        }
        Ok(())
    }
    fn flex(&self, mut items: &mut [Item], composer: &mut Composer) -> Result<(), String> {
        let direction = get(self.props, "direction").unwrap_or("row");
        let main = match direction {
            "row" | "row-reverse" => 0,
            "column" | "column-reverse" => 1,
            _ => return Err("Invalid direction".into()),
        };
        let cross = 1 - main;
        let wrap = match get(self.props, "wrap").unwrap_or("nowrap") {
            "wrap" => true,
            "nowrap" => false,
            _ => return Err("Invalid wrap".into()),
        };
        let align = get(self.props, "align").unwrap_or("start");
        let justify = get(self.props, "justify").unwrap_or("start");
        let available = self.extent[main];
        if main == 1 && align == "stretch" && !wrap {
            for item in items.iter_mut() {
                item.size[0] = self.extent[0];
                composer.reflow(item.node, &mut item.size)?
            }
        }
        let mut offset = self.pad;
        while !items.is_empty() {
            let mut used = 0.;
            let mut n = 0;
            for item in items.iter() {
                let extra = item.size[main] + if n > 0 { self.gap } else { 0. };
                if wrap && n > 0 && used + extra > available + 1e-8 {
                    break;
                }
                used += extra;
                n += 1;
            }
            let (line, rest) = items.split_at_mut(n);
            items = rest;
            let mut free = available - used;
            let mut weights = vec![];
            for item in line.iter() {
                let (key, default, scale) = if free >= 0. {
                    ("grow", "0", 1.)
                } else {
                    ("shrink", "1", item.size[main])
                };
                let factor = get(&item.node.props, key)
                    .unwrap_or(default)
                    .parse::<f64>()
                    .ok()
                    .filter(|x| x.is_finite() && *x >= 0.)
                    .ok_or("Invalid flex factor")?;
                weights.push(factor * scale);
            }
            for _ in 0..=n {
                let total = weights.iter().sum::<f64>();
                if total == 0. || free.abs() < 1e-9 {
                    break;
                }
                for (item, w) in line.iter_mut().zip(&mut weights) {
                    item.size[main] = (item.size[main] + free * (*w / total)).max(0.);
                    if item.size[main] == 0. {
                        *w = 0.
                    }
                }
                free = available
                    - self.gap * (n - 1) as f64
                    - line.iter().map(|i| i.size[main]).sum::<f64>();
            }
            if main == 0 {
                for item in line.iter_mut() {
                    composer.reflow(item.node, &mut item.size)?
                }
            }
            let span = if wrap {
                line.iter().map(|i| i.size[cross]).fold(0., f64::max)
            } else {
                self.extent[cross]
            };
            let spare = free.max(0.);
            let (mut cursor, extra) = match justify {
                "start" => (0., 0.),
                "end" => (spare, 0.),
                "center" => (spare / 2., 0.),
                "space-between" => (0., spare / (n - 1).max(1) as f64),
                "space-around" => (spare / (2 * n) as f64, spare / n as f64),
                "space-evenly" => (spare / (n + 1) as f64, spare / (n + 1) as f64),
                _ => return Err("Invalid justify".into()),
            };
            for item in line {
                let delta = span - item.size[cross];
                item.at[cross] = offset
                    + match align {
                        "center" => delta / 2.,
                        "end" => delta,
                        "start" => 0.,
                        "stretch" => {
                            item.size[cross] = span;
                            0.
                        }
                        _ => return Err("Invalid align".into()),
                    };
                let size = item.size[main];
                item.at[main] = self.pad
                    + if direction.ends_with("-reverse") {
                        available - cursor - size
                    } else {
                        cursor
                    };
                cursor += size + self.gap + extra;
            }
            offset += span + self.gap;
        }
        Ok(())
    }
}
