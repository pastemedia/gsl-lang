//! PDF navigation uses final GIR page indices. Allocate page references before
//! writing any artwork so that annotations can also point forward.
use super::{pt, Pdf, Rect, Ref, Result, Value};
use pdf_writer::{
    types::{ActionType, AnnotationType},
    Str, TextStr,
};

fn nodes(page: &Value) -> Vec<(&Value, f64, f64, f64)> {
    let mut out = Vec::new();
    let mut stack = vec![];
    for layer in page["layers"].as_array().into_iter().flatten().rev() {
        if layer["visible"] != false
            && layer["opacity"].as_f64() != Some(0.)
            && layer["is_plate"] != true
        {
            for n in layer["nodes"].as_array().into_iter().flatten().rev() {
                stack.push((n, 0., 0., 0_f64));
            }
        }
    }
    while let Some((n, x, y, angle)) = stack.pop() {
        if n["visible"] == false || n["opacity"].as_f64() == Some(0.) {
            continue;
        }
        let (sin, cos) = angle.sin_cos();
        let dx = n["geometry"]["x_mm"].as_f64().unwrap_or_default();
        let dy = n["geometry"]["y_mm"].as_f64().unwrap_or_default();
        let (x, y) = (x + cos * dx - sin * dy, y + sin * dx + cos * dy);
        if n["kind"] == "text" {
            out.push((n, x, y, angle));
        }
        let rotation = angle + n["rotate_deg"].as_f64().unwrap_or_default().to_radians();
        for child in n["children"].as_array().into_iter().flatten().rev() {
            stack.push((child, x, y, rotation));
        }
    }
    out
}

pub(super) fn outline(
    pdf: &mut Pdf,
    alloc: &mut Ref,
    pages: &Value,
    refs: &[Option<Ref>],
) -> Option<Ref> {
    struct Entry<'a> {
        id: Ref,
        title: &'a str,
        page: Ref,
        parent: usize,
        children: Vec<usize>,
        count: usize,
    }
    let root = alloc.bump();
    let mut entries = vec![Entry {
        id: root,
        title: "",
        page: root,
        parent: 0,
        children: vec![],
        count: 0,
    }];
    let mut path = vec![(0, 0)];
    for (page, id) in pages.as_array()?.iter().zip(refs) {
        let Some(id) = id else { continue };
        for (n, _, _, _) in nodes(page) {
            let t = &n["text"];
            let Some(level) = t["bookmark_level"].as_u64().filter(|n| (1..=6).contains(n)) else {
                continue;
            };
            while path.last()?.0 >= level {
                path.pop();
            }
            let parent = path.last()?.1;
            let index = entries.len();
            entries[parent].children.push(index);
            for &(_, i) in &path {
                entries[i].count += 1;
            }
            entries.push(Entry {
                id: alloc.bump(),
                title: t["content"].as_str()?,
                page: *id,
                parent,
                children: vec![],
                count: 0,
            });
            path.push((level, index));
        }
    }
    let first = *entries[0].children.first()?;
    pdf.outline(root)
        .first(entries[first].id)
        .last(entries[*entries[0].children.last()?].id)
        .count(entries[0].count as i32);
    for parent in &entries {
        for (i, &index) in parent.children.iter().enumerate() {
            let entry = &entries[index];
            let mut child = pdf.outline_item(entry.id);
            child
                .title(TextStr(entry.title))
                .parent(entries[entry.parent].id);
            child.dest().page(entry.page).fit();
            if i > 0 {
                child.prev(entries[parent.children[i - 1]].id);
            }
            if let Some(&next) = parent.children.get(i + 1) {
                child.next(entries[next].id);
            }
            if let Some(&first) = entry.children.first() {
                child
                    .first(entries[first].id)
                    .last(entries[*entry.children.last()?].id)
                    .count(entry.count as i32);
            }
        }
    }
    Some(root)
}

pub(super) fn links(
    pdf: &mut Pdf,
    alloc: &mut Ref,
    page: &Value,
    refs: &[Option<Ref>],
    inset: f32,
    height: f32,
    tagged: Option<(Ref, i32)>,
) -> Result<Vec<Ref>> {
    let mut result = vec![];
    for (n, x, y, angle) in nodes(page) {
        let t = &n["text"];
        let uri = t["href"].as_str();
        if uri.is_some_and(|v| !gsl_syntax::valid_web_link(v)) {
            return Err("Invalid PDF hyperlink".into());
        }
        let rows = t["line_links"].as_array();
        if rows.is_none() && uri.is_none() && t["link_page"].is_null() {
            continue;
        }
        let w = n["geometry"]["w_mm"].as_f64().unwrap_or_default();
        let h = n["geometry"]["h_mm"].as_f64().unwrap_or_default();
        let step = t["font_size_pt"].as_f64().unwrap_or(12.) * 25.4 / 72.
            * t["line_height"].as_f64().unwrap_or(1.25);
        let (s, c) = angle.sin_cos();
        let (cx, cy) = (x + (c * w - s * h) / 2., y + (s * w + c * h) / 2.);
        let (s, c) = (angle + n["rotate_deg"].as_f64().unwrap_or_default().to_radians()).sin_cos();
        for i in 0..rows.map_or(1, Vec::len) {
            let target = if uri.is_none() {
                let number = rows
                    .map_or(&t["link_page"], |v| &v[i])
                    .as_u64()
                    .and_then(|n| n.checked_sub(1))
                    .ok_or("Invalid page destination")?;
                let Some(id) = refs
                    .get(number as usize)
                    .ok_or("Page destination out of range")?
                else {
                    continue;
                };
                Some(*id)
            } else {
                None
            };
            let rh = if rows.is_some() { step } else { h };
            if w <= 0. || rh <= 0. {
                return Err("Link needs a positive text frame".into());
            }
            let dy = if rows.is_some() {
                step * (i as f64 + 0.5) - h / 2.
            } else {
                0.
            };
            let (mx, my) = (cx - s * dy, cy + c * dy);
            let (a, b) = (
                (c.abs() * w + s.abs() * rh) / 2.,
                (s.abs() * w + c.abs() * rh) / 2.,
            );
            let id = alloc.bump();
            let mut link = pdf.annotation(id);
            if let Some((pg, base)) = tagged {
                link.page(pg)
                    .struct_parent(base + result.len() as i32)
                    .contents(TextStr(
                        t["link_description"]
                            .as_str()
                            .or_else(|| t["content"].as_str())
                            .unwrap_or_default(),
                    ));
            }
            link.subtype(AnnotationType::Link)
                .border(0., 0., 0., None)
                .rect(Rect::new(
                    inset + pt(mx - a),
                    height - inset - pt(my + b),
                    inset + pt(mx + a),
                    height - inset - pt(my - b),
                ));
            if let Some(dest) = target {
                link.action()
                    .action_type(ActionType::GoTo)
                    .destination()
                    .page(dest)
                    .fit();
            }
            if let Some(url) = uri {
                link.action()
                    .action_type(ActionType::Uri)
                    .uri(Str(url.as_bytes()));
            }
            result.push(id);
        }
    }
    Ok(result)
}
