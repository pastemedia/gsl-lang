//! Physical press layout in millimetres, measured from the sheet's lower left.
use super::{pt, Content, Finish, Name, Pdf, Rect, Ref, Result, Value};
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet};

const STOCK: [(&str, [f64; 2]); 5] = [
    ("A4", [210., 297.]),
    ("A3", [297., 420.]),
    ("SRA3", [320., 450.]),
    ("B2", [500., 707.]),
    ("A2", [420., 594.]),
];
const MAX_ITEMS: usize = 100_000;

fn stock(spec: &str) -> Result<[f64; 2]> {
    let key = spec.trim().to_ascii_uppercase();
    let base = key.strip_suffix("-LANDSCAPE").unwrap_or(&key);
    if let Some((_, [w, h])) = STOCK.iter().find(|(k, _)| *k == base) {
        return Ok(if base == key { [*w, *h] } else { [*h, *w] });
    }
    let (x, y) = key
        .split_once('X')
        .ok_or("Expected a sheet preset or WIDTHxHEIGHT in mm")?;
    let parse = |s: &str| {
        let s = s.trim();
        s.strip_suffix("MM").unwrap_or(s).trim().parse::<f64>()
    };
    let size = [parse(x)?, parse(y)?];
    if !size.iter().all(|n| n.is_finite() && *n > 0. && *n <= 5080.) {
        return Err("Sheet dimensions must be positive and at most 5080 mm".into());
    }
    Ok(size)
}

#[derive(Clone, Copy)]
pub(super) struct Run {
    pub first: usize,
    pub count: usize,
}

#[derive(Clone, Copy, Default, serde::Deserialize, serde::Serialize)]
#[serde(rename_all = "kebab-case")]
pub(super) enum Order {
    #[default]
    Sequential,
    CutAndStack,
}

#[derive(Default, serde::Deserialize)]
#[serde(default, deny_unknown_fields)]
pub(super) struct Options {
    pub order: Option<Order>,
    pub mode: Option<String>,
    pub sheet: Option<String>,
    pub gutter: Option<f64>,
    pub margin: Option<f64>,
    pub duplex: bool,
    pub flip: Option<String>,
    pub offset: [f64; 2],
    pub creep: f64,
    pub copies: Option<usize>,
    pub optimize: bool,
}

#[derive(Clone, Copy)]
struct Slot {
    page: Option<usize>,
    x: f64,
    y: f64,
    w: f64,
    h: f64,
    rotation: i16,
    shift: f64,
}

impl Slot {
    fn back(mut self, [sw, sh]: [f64; 2], mirror_x: bool, [dx, dy]: [f64; 2]) -> Self {
        if mirror_x {
            self.x = sw - self.x - self.w;
        } else {
            self.y = sh - self.y - self.h;
        }
        self.x += dx;
        self.y += dy;
        self.rotation = -self.rotation;
        self.page = self.page.map(|i| i + 1);
        self
    }
}

pub(super) struct Plan {
    sheet: [f64; 2],
    sides: Vec<Vec<Slot>>,
    run: Option<Run>,
    order: Order,
    booklet: bool,
    pub(super) duplex: bool,
    mirror_x: bool,
    crop: bool,
    bleed: f64,
    capacity: usize,
    gutter: f64,
    offset: [f64; 2],
    creep: f64,
}

fn fit(space: f64, size: f64, gap: f64) -> usize {
    (((space + gap + 1e-8) / (size + gap)).floor() as usize).min(MAX_ITEMS + 1)
}

// Enumerate every split into bands of upright and quarter-turn pieces.
// Transposing the axes also searches vertical bands. Prefer fewer rotations on ties.
fn pack(
    sheet: [f64; 2],
    trim: [f64; 2],
    margin: [f64; 2],
    gap: f64,
    optimize: bool,
) -> Result<Vec<Slot>> {
    let mut best = (0, 0);
    let mut layout = vec![];
    for vertical in [false, true] {
        let axes = |[x, y]: [f64; 2]| if vertical { [y, x] } else { [x, y] };
        let [sw, sh] = axes(sheet);
        let [w, h] = axes(trim);
        let [mx, my] = axes(margin);
        let (width, height) = (sw - 2. * mx, sh - 2. * my);
        let cols = fit(width, w, gap);
        let turned = if optimize { fit(width, h, gap) } else { 0 };
        let max_rows = if cols == 0 { 0 } else { fit(height, h, gap) };
        let mut split = None;
        for rows in (0..=max_rows).rev() {
            let extra = if turned == 0 {
                0
            } else {
                fit(height - rows as f64 * (h + gap), w, gap)
            };
            let count = rows * cols + extra * turned;
            if count > MAX_ITEMS {
                return Err("Too many items on sheet".into());
            }
            let score = (count, rows * cols);
            if score <= best {
                continue;
            }
            best = score;
            split = Some((rows, extra));
        }
        if let Some((rows, extra)) = split {
            layout.clear();
            let mut y = (sh - (rows as f64 * (h + gap) + extra as f64 * (w + gap) - gap)) / 2.;
            for (n, m, a, b, rotation) in [(rows, cols, w, h, 0), (extra, turned, h, w, 90)] {
                let start = (sw - (m as f64 * (a + gap) - gap)) / 2.;
                for _ in 0..n {
                    for i in 0..m {
                        let [x, y] = axes([start + i as f64 * (a + gap), y]);
                        let [w, h] = axes([a, b]);
                        layout.push(Slot {
                            page: None,
                            x,
                            y,
                            w,
                            h,
                            rotation,
                            shift: 0.,
                        });
                    }
                    y += b + gap;
                }
            }
        }
    }
    Ok(layout)
}

impl Options {
    pub fn plan(
        &self,
        gir: &Value,
        selected: Option<usize>,
        run: Option<Run>,
        crop: bool,
        bleed: bool,
    ) -> Result<Plan> {
        let booklet = match self.mode.as_deref().unwrap_or("step-and-repeat") {
            "step-and-repeat" => false,
            "saddle-stitch" => true,
            _ => return Err("Unknown imposition mode".into()),
        };
        let pages = gir["document"]["pages"].as_array().ok_or("Missing pages")?;
        let duplex = self.duplex || booklet;
        let start = selected.unwrap_or(0);
        let stride = if duplex { 2 } else { 1 };
        let order = self.order.unwrap_or_default();
        let end = if let Some(job) = run {
            if selected.is_some() || booklet || self.copies.is_some() {
                return Err("Variable data uses one piece per record. Omit page, copies and booklet settings".into());
            }
            if job.count == 0 || job.count > MAX_ITEMS {
                return Err("Select between 1 and 100000 records".into());
            }
            if pages.len() != job.count * stride {
                return Err(format!(
                    "Expected {stride} template page(s) per record for this layout"
                )
                .into());
            }
            pages.len()
        } else if self.order.is_some() {
            return Err("Record order requires a dataset".into());
        } else if booklet {
            pages.len()
        } else {
            start.saturating_add(stride)
        };
        if booklet
            && (selected.is_some()
                || self.copies.is_some()
                || self.gutter.is_some()
                || self.flip.is_some())
        {
            return Err(
                "Saddle-stitch uses all pages, one signature and a fixed vertical fold".into(),
            );
        }
        if !booklet && self.creep != 0. {
            return Err("Creep requires saddle-stitch".into());
        }
        if !duplex && (self.offset != [0., 0.] || self.flip.is_some()) {
            return Err("Back options require duplex".into());
        }
        let chosen = pages
            .get(start..end)
            .filter(|s| !s.is_empty())
            .ok_or("Missing page or duplex back")?;
        let size = |p: &Value| ["w_mm", "h_mm"].map(|k| p["trim_box"][k].as_f64().unwrap_or(0.));
        let [w, h] = size(&chosen[0]);
        if w <= 0.
            || h <= 0.
            || chosen.iter().any(|p| {
                let [x, y] = size(p);
                (w - x).abs() > 1e-6 || (h - y).abs() > 1e-6
            })
        {
            return Err("Imposition requires matching positive page trims".into());
        }
        let bleed = if bleed {
            chosen
                .iter()
                .map(|p| p["bleed_mm"].as_f64().unwrap_or(0.))
                .fold(0., f64::max)
        } else {
            0.
        };
        let gap = self.gutter.unwrap_or(6.);
        let margin = self.margin.unwrap_or(12.);
        if ![gap, margin, self.creep, self.offset[0], self.offset[1]]
            .iter()
            .all(|x| x.is_finite())
            || gap < 0.
            || margin < 0.
        {
            return Err("Expected finite geometry and nonnegative gutter and margin".into());
        }
        if gap > 5080. {
            return Err("Gutter exceeds maximum sheet size".into());
        }
        let reserve = bleed + if crop { 6. } else { 0. };
        let margin = self.offset.map(|v| margin.max(reserve + v.abs()));
        let gutter = if booklet { 0. } else { gap.max(2. * bleed) };
        let spec = self.sheet.as_deref().unwrap_or(if run.is_some() {
            "auto"
        } else if booklet {
            "SRA3-LANDSCAPE"
        } else {
            "SRA3"
        });
        let auto = spec.trim().eq_ignore_ascii_case("auto");
        let quantity = run.map(|job| job.count).or(self.copies);
        let candidates = if auto && run.is_some() {
            STOCK
                .into_iter()
                .flat_map(|(_, [w, h])| [[w, h], [h, w]])
                .collect()
        } else if auto {
            STOCK
                .into_iter()
                .map(|(_, [w, h])| if booklet { [h, w] } else { [w, h] })
                .collect()
        } else {
            vec![stock(spec)?]
        };
        let mut best = None;
        let mut cost = (f64::INFINITY, usize::MAX);
        for sheet in candidates {
            let [sw, sh] = sheet;
            let layout = if booklet {
                if 2. * w + 2. * margin[0] > sw + 1e-8 || h + 2. * margin[1] > sh + 1e-8 {
                    continue;
                }
                vec![]
            } else {
                pack(sheet, [w, h], margin, gutter, self.optimize || auto)?
            };
            let capacity = if booklet { 2 } else { layout.len() };
            if capacity == 0 {
                continue;
            }
            let unit_cost = if booklet {
                sw * sh
            } else if let Some(n) = quantity {
                sw * sh * n.div_ceil(capacity) as f64
            } else {
                sw * sh / capacity as f64
            };
            let unit_cost = (unit_cost, run.map_or(0, |job| job.count.div_ceil(capacity)));
            if unit_cost < cost {
                cost = unit_cost;
                best = Some((sheet, layout, capacity));
            }
        }
        let (sheet, layout, capacity) =
            best.ok_or("Artwork, bleed and marks do not fit on the sheet")?;
        let [sw, sh] = sheet;
        let mirror_x = match self.flip.as_deref() {
            None => true,
            Some("long-edge") => sh >= sw,
            Some("short-edge") => sh < sw,
            _ => return Err("Expected long-edge or short-edge".into()),
        };
        let mut sides = vec![];
        if booklet {
            let sheets = pages.len().div_ceil(4);
            if sheets > MAX_ITEMS / 4 || self.creep.abs() * (sheets - 1) as f64 >= w {
                return Err("Excessive signature size or creep".into());
            }
            let padded = sheets * 4;
            for i in 0..sheets {
                let n = 2 * i;
                for (back, pair) in [
                    (false, [padded - 1 - n, n]),
                    (true, [n + 1, padded - 2 - n]),
                ] {
                    let [dx, dy] = if back { self.offset } else { [0.; 2] };
                    sides.push(
                        pair.into_iter()
                            .enumerate()
                            .map(|(j, index)| Slot {
                                page: (index < pages.len()).then_some(index),
                                x: sw / 2. + dx + if j == 0 { -w } else { 0. },
                                y: (sh - h) / 2. + dy,
                                w,
                                h,
                                rotation: 0,
                                shift: self.creep * i as f64 * if j == 0 { 1. } else { -1. },
                            })
                            .collect(),
                    );
                }
            }
        } else {
            let copies = quantity.unwrap_or(capacity);
            if copies == 0 || copies > MAX_ITEMS {
                return Err("Copies must be between 1 and 100000".into());
            }
            let sheets = copies.div_ceil(capacity);
            for sheet_index in 0..sheets {
                // Keep slot positions fixed across sheets. Piles collected in
                // slot order then reproduce the original dataset after cutting.
                let mut items = Vec::new();
                for (slot_index, mut slot) in layout.iter().copied().enumerate() {
                    let index = match order {
                        Order::Sequential => sheet_index * capacity + slot_index,
                        Order::CutAndStack => slot_index * sheets + sheet_index,
                    };
                    if index >= copies {
                        break;
                    }
                    slot.page = Some(if run.is_some() { index * stride } else { start });
                    items.push(slot);
                }
                let back = duplex.then(|| {
                    items
                        .iter()
                        .map(|slot| slot.back(sheet, mirror_x, self.offset))
                        .collect()
                });
                sides.push(items);
                sides.extend(back);
            }
        }
        for slot in sides.iter().flatten() {
            if slot.x < reserve - 1e-7
                || slot.y < reserve - 1e-7
                || slot.x + slot.w + reserve > sw + 1e-7
                || slot.y + slot.h + reserve > sh + 1e-7
            {
                return Err("Back offset moves bleed or marks off sheet".into());
            }
        }
        Ok(Plan {
            run,
            order,
            sheet,
            sides,
            booklet,
            duplex,
            mirror_x,
            crop,
            bleed,
            capacity,
            gutter,
            offset: self.offset,
            creep: self.creep,
        })
    }
}

impl Plan {
    pub fn select(&self, options: &mut gsl_gir::preflight::Options) {
        if !self.booklet && self.run.is_none() {
            options.page.get_or_insert(0);
            options.include_back = self.duplex;
        }
    }

    pub fn description(&self) -> String {
        let sides = self.sides.len();
        let physical = if self.duplex { sides / 2 } else { sides };
        format!(
            "{} × {} mm · {}-up · {physical} physical sheets · {sides} PDF pages",
            self.sheet[0], self.sheet[1], self.capacity
        )
    }

    pub fn summary(&self) -> Value {
        let [w, h] = self.sheet;
        let n = if self.duplex { 2 } else { 1 };
        let first = &self.sides[0][0];
        let flip = if self.mirror_x == (h >= w) {
            "long-edge"
        } else {
            "short-edge"
        };
        let placements: Vec<_> = self
            .sides
            .iter()
            .map(|side| {
                side.iter()
                    .map(|s| {
                        let mut item = json!({
                            "page":s.page,"trim_mm":[s.x,s.y,s.w,s.h],
                            "rotation_deg":s.rotation,"shift_x_mm":s.shift
                        });
                        if let (Some(run), Some(page)) = (self.run, s.page) {
                            item["record"] = json!(run.first + page / n);
                        }
                        item
                    })
                    .collect::<Vec<_>>()
            })
            .collect();
        let mut summary = json!({
            "mode":if self.booklet {"saddle-stitch"} else {"step-and-repeat"},
            "sheet_mm":self.sheet,"sheets_generated":self.sides.len(),"physical_sheets":self.sides.len()/n,
            "items_per_sheet":self.capacity,"duplex":self.duplex,"flip":self.duplex.then_some(flip),
            "gutter_mm":self.gutter,"crop_marks":self.crop,"back_offset_mm":self.offset,"creep_mm":self.creep,
            "trim_utilization_percent":100.*first.w*first.h*self.capacity as f64/(w*h),
            "sides":placements
        });
        if let Some(job) = self.run {
            summary["mode"] = json!("variable-data");
            summary["order"] = json!(self.order);
            summary["records"] = json!(job.count);
            summary["first_record"] = json!(job.first);
            summary["job_utilization_percent"] = json!(
                100. * first.w * first.h * job.count as f64
                    / (w * h * (self.sides.len() / n) as f64)
            );
        }
        summary
    }

    pub fn preferences(&self, cat: &mut pdf_writer::writers::Catalog, pdfx: bool) {
        let mut prefs = cat.viewer_preferences();
        prefs.pair(Name(b"PrintScaling"), Name(b"None"));
        // /Duplex was introduced in 1.7. PDF/X-4 uses 1.6.
        if !pdfx {
            let mode: &[u8] = if !self.duplex {
                b"Simplex"
            } else if self.mirror_x == (self.sheet[1] >= self.sheet[0]) {
                b"DuplexFlipLongEdge"
            } else {
                b"DuplexFlipShortEdge"
            };
            prefs.pair(Name(b"Duplex"), Name(mode));
        }
    }

    fn marks(&self, c: &mut Content, side: &[Slot]) {
        let mut xs = BTreeSet::new();
        let mut ys = BTreeSet::new();
        for s in side {
            for x in [s.x, s.x + s.w] {
                xs.insert((x * 1e6).round() as i64);
            }
            for y in [s.y, s.y + s.h] {
                ys.insert((y * 1e6).round() as i64);
            }
        }
        let first = |set: &BTreeSet<i64>| *set.first().unwrap() as f64 / 1e6;
        let last = |set: &BTreeSet<i64>| *set.last().unwrap() as f64 / 1e6;
        let (left, right, bottom, top) = (first(&xs), last(&xs), first(&ys), last(&ys));
        c.save_state()
            .set_stroke_cmyk(0., 0., 0., 1.)
            .set_line_width(0.35);
        // Project trim cuts to the outer waste only, never across neighbouring bleeds.
        for y in ys {
            let y = pt(y as f64 / 1e6);
            for (x, dir) in [(left, -1.), (right, 1.)] {
                c.move_to(pt(x + dir * (self.bleed + 1.)), y)
                    .line_to(pt(x + dir * (self.bleed + 5.)), y);
            }
        }
        c.stroke();
        for x in xs {
            let x = x as f64 / 1e6;
            c.save_state();
            if self.booklet && (x - (left + right) / 2.).abs() < 1e-5 {
                c.set_dash_pattern([2., 2.], 0.);
            }
            for (y, dir) in [(bottom, -1.), (top, 1.)] {
                c.move_to(pt(x), pt(y + dir * (self.bleed + 1.)))
                    .line_to(pt(x), pt(y + dir * (self.bleed + 5.)));
            }
            c.stroke().restore_state();
        }
        c.restore_state();
    }

    pub fn write(
        &self,
        pdf: &mut Pdf,
        alloc: &mut Ref,
        pages: Ref,
        forms: &BTreeMap<usize, (Ref, f64)>,
    ) -> Vec<Ref> {
        let [w, h] = self.sheet.map(pt);
        let bounds = Rect::new(0., 0., w, h);
        let mut kids = vec![];
        for side in &self.sides {
            let id = alloc.bump();
            let stream = alloc.bump();
            kids.push(id);
            let mut page = pdf.page(id);
            page.parent(pages)
                .contents(stream)
                .media_box(bounds)
                .trim_box(bounds)
                .bleed_box(bounds);
            let mut c = Content::new();
            {
                let mut resources = page.resources();
                let mut objects = resources.x_objects();
                let mut used = BTreeSet::new();
                for (j, s) in side.iter().enumerate() {
                    let Some(i) = s.page else { continue };
                    let (art, b) = forms[&i];
                    let key = format!("Page{i}");
                    let name = Name(key.as_bytes());
                    if used.insert(i) {
                        objects.pair(name, art);
                    }
                    let (x, y, w, h) = (s.x - b, s.y - b, s.w + 2. * b, s.h + 2. * b);
                    let left = if self.booklet && j == 1 { s.x } else { x };
                    let right = if self.booklet && j == 0 {
                        s.x + s.w
                    } else {
                        x + w
                    };
                    let matrix = match s.rotation {
                        90 => [0., h, -w, 0., x + w, y],
                        -90 => [0., -h, w, 0., x, y + h],
                        _ => [w, 0., 0., h, x + s.shift, y],
                    };
                    c.save_state()
                        .rect(pt(left), pt(y), pt(right - left), pt(h))
                        .clip_nonzero()
                        .end_path()
                        .transform(matrix.map(pt))
                        .x_object(name)
                        .restore_state();
                }
            }
            page.finish();
            if self.crop {
                self.marks(&mut c, side);
            }
            pdf.stream(stream, &c.finish());
        }
        kids
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cut_piles_restore_record_order_including_partial_rotated_sheets() {
        let page = json!({"trim_box":{"w_mm":45,"h_mm":30}});
        for count in 1..=35 {
            for duplex in [false, true] {
                let stride = if duplex { 2 } else { 1 };
                let gir = json!({"document":{"pages":vec![page.clone();count*stride]}});
                let options = Options {
                    order: Some(Order::CutAndStack),
                    sheet: Some("120x130".into()),
                    margin: Some(10.),
                    gutter: Some(0.),
                    optimize: true,
                    duplex,
                    flip: duplex.then(|| "short-edge".into()),
                    ..Default::default()
                };
                let plan = options
                    .plan(&gir, None, Some(Run { first: 4, count }), true, true)
                    .unwrap();
                assert_eq!(plan.capacity, 7);
                let mut next = 0;
                for slot in 0..plan.capacity {
                    for sheet in plan.sides.chunks(stride) {
                        let Some(face) = sheet[0].get(slot) else {
                            continue;
                        };
                        assert_eq!(face.page, Some(next * stride));
                        if duplex {
                            let back = sheet[1][slot];
                            assert_eq!(back.page, Some(next * stride + 1));
                            assert_eq!(back.rotation, -face.rotation);
                            assert_eq!(back.x, face.x);
                            assert_eq!(face.y + face.h + back.y, 130.);
                        }
                        next += 1;
                    }
                }
                assert_eq!(next, count);
            }
        }
    }

    #[test]
    fn automatic_stock_minimizes_whole_job_area() {
        let page = json!({"trim_box":{"w_mm":90,"h_mm":55},"bleed_mm":3});
        for count in [1, 9, 10, 23, 47, 100] {
            let gir = json!({"document":{"pages":vec![page.clone();count]}});
            let run = Some(Run { first: 1, count });
            let plan = Options::default()
                .plan(&gir, None, run, true, true)
                .unwrap();
            let cost = |p: &Plan| {
                (
                    p.sheet[0] * p.sheet[1] * p.sides.len() as f64,
                    p.sides.len(),
                )
            };
            for (name, _) in STOCK {
                for suffix in ["", "-LANDSCAPE"] {
                    let other = Options {
                        sheet: Some(format!("{name}{suffix}")),
                        optimize: true,
                        ..Default::default()
                    }
                    .plan(&gir, None, run, true, true)
                    .unwrap();
                    assert!(cost(&plan) <= cost(&other));
                }
            }
        }
    }

    #[test]
    fn optimized_bands_preserve_trim_spacing_and_margins() {
        for sheet in [[120., 130.], [130., 120.], [210., 297.], [450., 320.]] {
            for trim in [
                [45., 30.],
                [30., 45.],
                [90., 55.],
                [105., 148.],
                [66.5, 37.25],
            ] {
                for gap in [0., 2.5, 6.] {
                    let fixed = pack(sheet, trim, [8., 10.], gap, false).unwrap();
                    let slots = pack(sheet, trim, [8., 10.], gap, true).unwrap();
                    assert!(slots.len() >= fixed.len());
                    for (index, a) in slots.iter().enumerate() {
                        let actual = if a.rotation == 0 {
                            [a.w, a.h]
                        } else {
                            [a.h, a.w]
                        };
                        assert_eq!(actual, trim);
                        assert!(a.x >= 8. && a.x + a.w <= sheet[0] - 8.);
                        assert!(a.y >= 10. && a.y + a.h <= sheet[1] - 10.);
                        for b in &slots[..index] {
                            assert!(
                                a.x + a.w + gap <= b.x
                                    || b.x + b.w + gap <= a.x
                                    || a.y + a.h + gap <= b.y
                                    || b.y + b.h + gap <= a.y
                            );
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn exact_fit_and_large_bleed_keep_artwork_separate() {
        let gir = json!({"document":{"pages":[{"trim_box":{"w_mm":40,"h_mm":50},"bleed_mm":5}]}});
        let settings = Options {
            sheet: Some("112x72".into()),
            margin: Some(0.),
            gutter: Some(0.),
            ..Default::default()
        };
        let plan = settings.plan(&gir, None, None, true, true).unwrap();
        assert_eq!(plan.capacity, 2);
        assert_eq!(plan.gutter, 10.);
        assert_eq!(plan.sides[0][0].x, 11.);
        assert_eq!(plan.sides[0][1].x, 61.);
    }
}
