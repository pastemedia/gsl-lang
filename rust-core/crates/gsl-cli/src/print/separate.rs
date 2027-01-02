//! Rasterize each process and named colorant independently. The red channel
//! stores ink strength on an opaque black background, including zero for paper.
use super::{color, usvg, DocumentAst, Path, Result};
use gsl_gir::inks::{Ink, Paints, Plan};
use moxcms::{ColorProfile, Layout, Transform8BitExecutor};
use resvg::tiny_skia::{
    Color, FillRule, FilterQuality, Mask, Paint, Pixmap, PixmapPaint, PremultipliedColorU8,
    Transform,
};
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashSet},
    sync::Arc,
};

struct Plate {
    name: String,
    file: String,
    alternate: [f32; 4],
    pix: Pixmap,
}

pub(super) struct Sheets {
    plates: Vec<Plate>,
    pub report: Value,
    display: Arc<Transform8BitExecutor>,
    limit: f64,
}

struct Renderer<'a> {
    plates: Vec<Plate>,
    plan: Plan<'a>,
    used: HashSet<String>,
    conversion: color::Conversion,
    overprint: bool,
}

fn byte(x: f32) -> u8 {
    (x * 255.).round() as u8
}

impl Renderer<'_> {
    fn path(
        &mut self,
        p: &usvg::Path,
        inks: Paints,
        t: Transform,
        clip: Option<&Mask>,
    ) -> Result<()> {
        if !p.is_visible() {
            return Ok(());
        }
        for stroke in [false, true] {
            let (preview, ink, alpha) = if stroke {
                let Some(s) = p.stroke() else { continue };
                (s.paint(), inks.stroke, s.opacity().get())
            } else {
                let Some(f) = p.fill() else { continue };
                (f.paint(), inks.fill, f.opacity().get())
            };
            if alpha != 1. {
                return Err("Transparent vector paint cannot be separated".into());
            }
            let ink = match ink {
                Some(ink) => ink,
                None => {
                    let usvg::Paint::Color(c) = preview else {
                        return Err("Expected solid ink".into());
                    };
                    let mut values = [0; 4];
                    self.conversion
                        .convert(&[c.red, c.green, c.blue], &mut values)?;
                    Ink::Process(values.map(|v| v as f32 / 255.))
                }
            };
            for (i, plate) in self.plates.iter_mut().enumerate() {
                // PDF overprint mode 1 leaves unpainted colorants untouched.
                // A named tint, even zero, explicitly paints that separation.
                let op = self.overprint && inks.overprint;
                let value = match ink {
                    Ink::Process(v) => {
                        let amount = v.get(i).copied().unwrap_or(0.);
                        if op && amount == 0. {
                            continue;
                        }
                        amount
                    }
                    Ink::Spot { name, tint, .. } if name == plate.name => tint,
                    Ink::Spot { .. } if op => continue,
                    _ => 0.,
                };
                let mut paint = Paint::default();
                paint.set_color_rgba8(byte(value), 0, 0, 255);
                if stroke {
                    plate.pix.stroke_path(
                        p.data(),
                        &paint,
                        &p.stroke().unwrap().to_tiny_skia(),
                        t,
                        clip,
                    );
                } else {
                    plate.pix.fill_path(p.data(), &paint, rule(p), t, clip);
                }
            }
        }
        Ok(())
    }

    fn image(&mut self, img: &usvg::Image, t: Transform, clip: Option<&Mask>) -> Result<()> {
        let bytes = match img.kind() {
            usvg::ImageKind::JPEG(b) | usvg::ImageKind::PNG(b) => b,
            _ => return Err("Unsupported separation image".into()),
        };
        let image = image::load_from_memory(bytes)?;
        let rgb = image.to_rgb8();
        let mut ink = vec![0; rgb.len() / 3 * 4];
        self.conversion.convert(&rgb, &mut ink)?;
        drop(rgb);
        let rgba = image.into_rgba8();
        let mut src = Pixmap::new(rgba.width(), rgba.height()).ok_or("Invalid image size")?;
        let paint = PixmapPaint {
            quality: FilterQuality::Bilinear,
            ..Default::default()
        };
        for (i, plate) in self.plates.iter_mut().enumerate() {
            for ((out, pixel), cmyk) in src
                .pixels_mut()
                .iter_mut()
                .zip(rgba.pixels())
                .zip(ink.as_chunks::<4>().0)
            {
                let a = pixel[3];
                let v = cmyk.get(i).copied().unwrap_or(0);
                let r = ((v as u16 * a as u16 + 127) / 255) as u8;
                *out = PremultipliedColorU8::from_rgba(r, 0, 0, a).unwrap();
            }
            plate.pix.draw_pixmap(0, 0, src.as_ref(), &paint, t, clip);
        }
        Ok(())
    }

    fn group(
        &mut self,
        g: &usvg::Group,
        parent: Transform,
        inherited: Paints,
        clip: Option<&Mask>,
    ) -> Result<()> {
        if g.opacity().get() != 1.
            || g.mask().is_some()
            || !g.filters().is_empty()
            || g.blend_mode() != usvg::BlendMode::Normal
        {
            return Err("Unsupported effects in separation preview".into());
        }
        let t = parent.pre_concat(g.transform());
        let mut local;
        let clip = if let Some(path) = g.clip_path() {
            let canvas = &self.plates[0].pix;
            local = Mask::new(canvas.width(), canvas.height()).ok_or("Invalid clip size")?;
            for node in path.root().children() {
                let usvg::Node::Path(p) = node else {
                    return Err("Unsupported clip geometry".into());
                };
                local.fill_path(p.data(), rule(p), true, t.pre_concat(path.transform()));
            }
            if let Some(previous) = clip {
                for (v, &a) in local.data_mut().iter_mut().zip(previous.data()) {
                    *v = ((*v as u16 * a as u16 + 127) / 255) as u8;
                }
            }
            Some(&local)
        } else {
            clip
        };
        for node in g.children() {
            let paints = if let Some(&p) = self.plan.paints.get(node.id()) {
                self.used.insert(node.id().to_string());
                p
            } else {
                inherited
            };
            match node {
                usvg::Node::Group(child) => self.group(child, t, paints, clip)?,
                usvg::Node::Text(text) => self.group(text.flattened(), t, paints, clip)?,
                usvg::Node::Path(p) => self.path(p, paints, t, clip)?,
                usvg::Node::Image(img) => self.image(img, t, clip)?,
            }
        }
        Ok(())
    }
}

fn rule(p: &usvg::Path) -> FillRule {
    match p.fill().map(|f| f.rule()) {
        Some(usvg::FillRule::EvenOdd) => FillRule::EvenOdd,
        _ => FillRule::Winding,
    }
}

const PROCESS: [&str; 4] = ["Cyan", "Magenta", "Yellow", "Black"];

fn spot_colors<'a>(plan: &Plan<'a>) -> Result<BTreeMap<&'a str, [f32; 4]>> {
    let mut spots = BTreeMap::new();
    for paints in plan.paints.values() {
        for ink in [paints.fill, paints.stroke].into_iter().flatten() {
            if let Ink::Spot {
                name, alternate, ..
            } = ink
            {
                if spots
                    .insert(name, alternate)
                    .is_some_and(|prev| prev != alternate)
                {
                    return Err(format!("Conflicting alternates for '{name}'").into());
                }
            }
        }
    }
    Ok(spots)
}

pub(super) fn names(gir: &Value, page: usize) -> Value {
    let plan = Plan::page(gir, &gir["document"]["pages"][page], true);
    let spots = spot_colors(&plan).unwrap_or_default();
    json!(PROCESS
        .into_iter()
        .chain(spots.into_keys())
        .collect::<Vec<_>>())
}

impl Sheets {
    pub fn render(
        proof: &color::Proof,
        doc: &DocumentAst,
        root: Option<&Path>,
        gir: &Value,
        limit: Option<f64>,
        overprint: bool,
    ) -> Result<Self> {
        let d = &gir["document"];
        let page = &d["pages"][proof.page];
        let limit = limit
            .or(gsl_gir::preflight::profile(d)["max_total_ink_coverage"].as_f64())
            .unwrap_or(300.);
        if !limit.is_finite() || limit <= 0. || limit > 400. {
            return Err("Expected TAC limit above 0 and at most 400".into());
        }
        let (profiles, tree, [w, h], scale) = proof.scene(doc, root, gir)?;
        let plan = Plan::page(gir, page, true);
        if let Some(err) = plan.invalid.first().or(plan.unsupported.first()) {
            return Err(err.clone().into());
        }
        let spots = spot_colors(&plan)?;
        let total = w as u64 * h as u64;
        if total * (4 + spots.len() as u64) > 50_000_000 {
            return Err("Plate raster budget exceeded, lower --ppi".into());
        }
        let mut plates = vec![];
        let mut files = HashSet::new();
        for (name, alternate) in PROCESS.map(|n| (n, [0.; 4])).into_iter().chain(spots) {
            let safe: String = name
                .chars()
                .map(|c| {
                    if c.is_ascii_alphanumeric() || c == '-' {
                        c
                    } else {
                        '_'
                    }
                })
                .collect();
            let mut file = format!("plate_{safe}.png");
            let mut suffix = 1;
            while !files.insert(file.to_lowercase()) {
                suffix += 1;
                file = format!("plate_{safe}_{suffix}.png");
            }
            let mut pix = Pixmap::new(w, h).ok_or("Invalid separation size")?;
            pix.fill(Color::BLACK);
            plates.push(Plate {
                name: name.into(),
                file,
                alternate,
                pix,
            });
        }
        let conversion = color::Conversion::new(&profiles, proof.intent, 400.)?;
        let mut render = Renderer {
            plates,
            plan,
            used: HashSet::new(),
            conversion,
            overprint,
        };
        render.group(tree.root(), scale, Paints::default(), None)?;
        for id in render.plan.paints.keys() {
            if !render.used.contains(*id) {
                return Err(format!("Missing geometry for '{id}'").into());
            }
        }
        let printer = color::profiles(&profiles)?.1;
        let display = printer.create_transform_8bit(
            Layout::Rgba,
            &ColorProfile::new_srgb(),
            Layout::Rgb,
            color::options(proof.intent),
        )?;
        let mut report = json!({"page_id":page["id"],"width":w,"height":h,"ppi":proof.ppi,"overprint":overprint,"plates":{},
            "total_pixels":total,"tac_limit_percent":limit,"profile":profiles.output.unwrap().1});
        for plate in &render.plates {
            let sum: u64 = plate.pix.pixels().iter().map(|p| p.red() as u64).sum();
            report["plates"][&plate.name] =
                json!({"file":plate.file,"coverage_percent":sum as f64*100./(total as f64*255.)});
        }
        let mut sheets = Self {
            plates: render.plates,
            report,
            display,
            limit,
        };
        let mut peak = 0.;
        let mut exceeded = 0u64;
        for i in 0..total as usize {
            let tac = sheets.tac(i);
            peak = f64::max(peak, tac);
            exceeded += u64::from(tac > limit);
        }
        sheets.report["max_tac_percent"] = json!(peak);
        sheets.report["tac_exceeded_pixels"] = json!(exceeded);
        Ok(sheets)
    }

    fn tac(&self, i: usize) -> f64 {
        self.plates[..4]
            .iter()
            .map(|p| p.pix.pixels()[i].red() as u16)
            .sum::<u16>() as f64
            * 100.
            / 255.
    }

    pub fn png(&self, view: &str) -> Result<Vec<u8>> {
        let first = &self.plates[0].pix;
        let (w, h) = (first.width(), first.height());
        let mut out = Vec::new();
        let encode = image::codecs::png::PngEncoder::new(&mut out);
        use image::ImageEncoder;
        if let Some(name) = view.strip_prefix("plate:") {
            let plate = self
                .plates
                .iter()
                .find(|p| p.name == name)
                .ok_or("Unknown plate")?;
            let gray: Vec<_> = plate.pix.pixels().iter().map(|p| 255 - p.red()).collect();
            encode.write_image(&gray, w, h, image::ExtendedColorType::L8)?;
        } else {
            let mut rgb = vec![0; w as usize * h as usize * 3];
            match view {
                "tac" => {
                    for (i, p) in rgb.as_chunks_mut::<3>().0.iter_mut().enumerate() {
                        let tac = self.tac(i);
                        *p = if tac > self.limit {
                            [230, 35, 40]
                        } else if tac == 0. {
                            [255; 3]
                        } else if tac >= 0.8 * self.limit {
                            [255, 184, 35]
                        } else {
                            [40, byte(0.85 - 0.45 * (tac / self.limit) as f32), 142]
                        };
                    }
                }
                "composite" => {
                    let mut row = vec![0; w as usize * 4];
                    for (y, line) in rgb.chunks_exact_mut(w as usize * 3).enumerate() {
                        for (x, pixel) in row.as_chunks_mut::<4>().0.iter_mut().enumerate() {
                            let i = y * w as usize + x;
                            for (c, value) in pixel.iter_mut().enumerate() {
                                let mut paper =
                                    1. - self.plates[c].pix.pixels()[i].red() as f32 / 255.;
                                for plate in &self.plates[4..] {
                                    paper *= 1.
                                        - plate.alternate[c] * plate.pix.pixels()[i].red() as f32
                                            / 255.;
                                }
                                *value = byte(1. - paper);
                            }
                        }
                        self.display.transform(&row, line)?;
                    }
                }
                _ => return Err("Unknown separation view".into()),
            }
            encode.write_image(&rgb, w, h, image::ExtendedColorType::Rgb8)?;
        }
        Ok(out)
    }
    pub fn save(&self, dir: &Path) -> Result<()> {
        for plate in &self.plates {
            super::publish(
                &dir.join(&plate.file),
                &self.png(&format!("plate:{}", plate.name))?,
                None,
                ".png",
            )?;
        }
        for (name, view) in [("tac_heatmap.png", "tac"), ("composite.png", "composite")] {
            super::publish(&dir.join(name), &self.png(view)?, None, ".png")?;
        }
        super::publish(
            &dir.join("separations.json"),
            &serde_json::to_vec_pretty(&self.report)?,
            None,
            ".json",
        )
    }
}
