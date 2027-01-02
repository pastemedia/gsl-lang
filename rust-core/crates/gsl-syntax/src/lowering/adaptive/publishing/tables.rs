//! Lower a fixed-size table to ordinary GIR rectangles and text, one header per page.
use super::{dimensions, get, length, resize, set, NodeAst};

fn cell(id: String, kind: &str, x: f64, y: f64, w: f64, h: f64, fill: &str) -> NodeAst {
    let mut n = NodeAst {
        id,
        kind: kind.into(),
        props: vec![],
        children: vec![],
    };
    set(&mut n.props, "at", format!("{x}mm {y}mm"));
    resize(&mut n, w, h);
    set(&mut n.props, "fill", fill.into());
    n
}

pub(super) fn split(table: &NodeAst, raw: &str) -> Result<Vec<NodeAst>, String> {
    let prop = |k| get(&table.props, k);
    let rows = crate::string_content(prop("rows").ok_or("Expected rows")?).replace("\\n", "\n");
    let rows: Vec<_> = rows.lines().filter(|s| !s.trim().is_empty()).collect();
    let (header, body) = rows.split_first().ok_or("Empty table")?;
    let limit = if raw.is_empty() {
        body.len()
    } else {
        raw.parse::<usize>()
            .ok()
            .filter(|n| (1..=10000).contains(n))
            .ok_or("Expected rows-per-page from 1 to 10000")?
    };
    let cols = header.split('|').count();
    if body.is_empty()
        || rows.iter().any(|r| r.split('|').count() != cols)
        || (body.len() + body.len().div_ceil(limit)) * cols > 50000
    {
        return Err("Use a header and rectangular data rows within the table cell limit".into());
    }
    let mut cells = vec![(1, 1); rows.len() * cols];
    if let Some(raw) = prop("merge-cells") {
        let data: Vec<Vec<_>> = rows.iter().map(|s| s.split('|').collect()).collect();
        if !raw.starts_with('"') || !raw.ends_with('"') {
            return Err("Expected quoted cell merges".into());
        }
        for spec in crate::string_content(raw).split(';') {
            let numbers = spec
                .split_whitespace()
                .map(|s| {
                    s.parse::<usize>()
                        .ok()
                        .filter(|n| (1..=50000).contains(n) && !s.starts_with(['0', '+']))
                        .ok_or("Expected positive cell coordinates")
                })
                .collect::<Result<Vec<_>, _>>()?;
            let [row, col, rs, cs] = *numbers.as_slice() else {
                return Err("Expected row column row-span column-span".into());
            };
            let (r, c) = (row - 1, col - 1);
            if r + rs > rows.len()
                || c + cs > cols
                || (rs == 1 && cs == 1)
                || (r == 0 && rs > 1)
                || (r > 0 && (r - 1) / limit != (r + rs - 2) / limit)
            {
                return Err("Merge exceeds table, header or page bounds".into());
            }
            for (i, line) in data.iter().enumerate().skip(r).take(rs) {
                for (j, value) in line.iter().enumerate().skip(c).take(cs) {
                    let slot = &mut cells[i * cols + j];
                    let anchor = (i, j) == (r, c);
                    if *slot != (1, 1) || (!anchor && !value.trim().is_empty()) {
                        return Err("Overlapping merge or nonempty covered cell".into());
                    }
                    *slot = if anchor { (rs, cs) } else { (0, 0) };
                }
            }
        }
    }
    let [width, height] = dimensions(table)?;
    let cw = width / cols as f64;
    let rh = height / (limit + 1) as f64;
    let pad = length(prop("padding").unwrap_or("1.8mm"))?;
    let fs = prop("font-size").unwrap_or("9pt");
    let font = length(fs)?;
    if pad < 0. || cw <= 2. * pad || rh < font * 1.15 + pad {
        return Err("Table cells are too small".into());
    }
    let mut pages = vec![];
    for (part, chunk) in body.chunks(limit).enumerate() {
        let mut group = NodeAst {
            id: table.id.clone(),
            kind: "group".into(),
            props: table
                .props
                .iter()
                .filter(|p| {
                    matches!(
                        p.key.as_str(),
                        "at" | "opacity"
                            | "visible"
                            | "rotate"
                            | "blend"
                            | "locked"
                            | "reading-order"
                    )
                })
                .cloned()
                .collect(),
            children: vec![],
        };
        if part > 0 {
            group.id.push_str(&format!("__p{}", part + 1));
        }
        resize(&mut group, width, rh * (chunk.len() + 1) as f64);
        for (i, row) in std::iter::once(header).chain(chunk).enumerate() {
            let bg = if i == 0 {
                prop("header-fill").unwrap_or("#1e3a8a")
            } else if (part * limit + i).is_multiple_of(2) {
                prop("stripe-fill").unwrap_or("#f1f5f9")
            } else {
                "#ffffff"
            };
            let fg = if i == 0 {
                prop("header-color").unwrap_or("#ffffff")
            } else {
                prop("fill").unwrap_or("#000000")
            };
            for (j, value) in row.split('|').enumerate() {
                let source = if i == 0 { 0 } else { part * limit + i };
                let (rs, cs) = cells[source * cols + j];
                if rs == 0 {
                    continue;
                }
                let (width, height) = (cw * cs as f64, rh * rs as f64);
                let id = format!("{}_r{i}_c{j}", group.id);
                let (x, y) = (j as f64 * cw, i as f64 * rh);
                let mut rect = cell(format!("{id}_bg"), "rect", x, y, width, height, bg);
                set(
                    &mut rect.props,
                    "stroke",
                    prop("stroke").unwrap_or("#cbd5e1").into(),
                );
                set(
                    &mut rect.props,
                    "stroke-width",
                    prop("stroke-width").unwrap_or("0.25mm").into(),
                );
                let mut text = cell(
                    format!("{id}_txt"),
                    "text",
                    x + pad,
                    y + ((height - font) * 0.45).max(0.5),
                    width - 2. * pad,
                    height - pad,
                    fg,
                );
                set(
                    &mut text.props,
                    "@cell",
                    format!("{} {} {rs} {cs}", i + 1, j + 1),
                );
                for (k, v) in [
                    (
                        "font-family",
                        prop("font-family").unwrap_or("\"Noto Sans\""),
                    ),
                    ("font-size", fs),
                    ("font-weight", if i == 0 { "700" } else { "400" }),
                    ("overflow", "clip"),
                    ("line-height", "1.15"),
                ] {
                    set(&mut text.props, k, v.into());
                }
                set(&mut text.props, "content", format!("\"{}\"", value.trim()));
                group.children.extend([rect, text]);
            }
        }
        pages.push(group);
    }
    Ok(pages)
}
