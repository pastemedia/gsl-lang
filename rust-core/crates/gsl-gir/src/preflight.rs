//! Print checks on resolved GIR. The project root is supplied by the caller,
//! never taken from a portable document's base_dir field.
use super::{codes, effects, images};
use gsl_syntax::{NodeAst, Prop};
use image::{DynamicImage, ImageDecoder, ImageReader};
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    path::{Path, PathBuf},
};

#[derive(Default)]
pub struct Options {
    pub min_ppi: Option<f64>,
    pub max_tac: Option<f64>,
    pub ppi: Option<f64>,
    pub require_cmyk: bool,
    pub convert_cmyk: bool,
    pub page: Option<usize>,
    pub include_back: bool,
}

pub struct Report {
    pub profiles: Option<super::icc::Profiles>,
    pub errors: Vec<Value>,
    pub warnings: Vec<Value>,
    checks: usize,
    profile: String,
    document: String,
}

impl Report {
    pub fn to_json(&self) -> Value {
        json!({"passed":self.errors.is_empty(),"document_id":self.document,
            "profile_name":self.profile,"checks_run":self.checks,"error_count":self.errors.len(),
            "warning_count":self.warnings.len(),"errors":self.errors,"warnings":self.warnings})
    }
    fn issue(&mut self, error: bool, code: &str, id: &str, message: impl Into<String>) {
        let diagnostic = json!({"severity":if error{"error"}else{"warning"},"code":code,"node_id":id,"message":message.into()});
        if error {
            self.errors.push(diagnostic)
        } else {
            self.warnings.push(diagnostic)
        }
    }
}

fn items(v: &Value) -> &[Value] {
    v.as_array().map_or(&[], Vec::as_slice)
}
fn num(v: &Value) -> f64 {
    v.as_f64().unwrap_or_default()
}
fn id(v: &Value) -> &str {
    v["id"].as_str().unwrap_or("")
}
fn size(v: &Value) -> [f64; 2] {
    [num(&v["w_mm"]), num(&v["h_mm"])]
}

/// Height check shared by Studio and print preflight (GSL-PRE-020).
pub fn text_overflows(n: &Value) -> bool {
    let [w, h] = size(&n["geometry"]);
    let t = &n["text"];
    let lines = items(&t["wrapped_lines"]).len().max(1);
    let height = lines as f64 * t["font_size_pt"].as_f64().unwrap_or(12.) * 25.4 / 72.
        * t["line_height"].as_f64().unwrap_or(1.25);
    t["overflowed"] == true || (w > 0. && h > 0. && height > h + 1e-6)
}

pub fn profile(doc: &Value) -> &Value {
    doc["outputs"]
        .get("press")
        .or_else(|| doc["outputs"].as_object()?.values().next())
        .unwrap_or(&Value::Null)
}
fn decode(path: &Path) -> Option<[f64; 2]> {
    let mut decoder = ImageReader::open(path)
        .ok()?
        .with_guessed_format()
        .ok()?
        .into_decoder()
        .ok()?;
    let (w, h) = decoder.dimensions();
    images::check_size(w, h).ok()?;
    let orientation = decoder.orientation().ok()?;
    let mut frame = DynamicImage::from_decoder(decoder).ok()?;
    frame.apply_orientation(orientation);
    Some([frame.width() as f64, frame.height() as f64])
}

struct Inspector {
    root: Option<PathBuf>,
    sizes: HashMap<PathBuf, Option<[f64; 2]>>,
    min_ppi: f64,
    max_tac: f64,
    code_ppi: f64,
    strict_sampling: bool,
    cmyk: bool,
    strict_fonts: bool,
    fonts: Option<cosmic_text::FontSystem>,
    report: Report,
}
impl Inspector {
    fn image(&mut self, n: &Value, w: f64, h: f64) {
        let src = n["image"]["src"].as_str().unwrap_or("");
        let file = self.root.as_ref().and_then(|root| {
            root.join(src)
                .canonicalize()
                .ok()
                .filter(|p| !Path::new(src).is_absolute() && p.starts_with(root) && p.is_file())
        });
        let Some(file) = file else {
            return self.report.issue(
                true,
                "GSL-PRE-010",
                id(n),
                format!("Missing or out-of-project raster asset '{src}'"),
            );
        };
        let Some([px, py]) = *self
            .sizes
            .entry(file.clone())
            .or_insert_with(|| decode(&file))
        else {
            return self.report.issue(
                true,
                "GSL-PRE-012",
                id(n),
                format!("Unreadable or oversized image '{src}'"),
            );
        };
        let (x, y) = (px * 25.4 / w, py * 25.4 / h);
        let density = if n["image"]["fit"] == "contain" {
            x.max(y)
        } else {
            x.min(y)
        };
        if density + 1e-8 < self.min_ppi {
            self.report.issue(
                true,
                "GSL-PRE-011",
                id(n),
                format!(
                    "Effective image resolution {density:.1} ppi is below {:.1} ppi",
                    self.min_ppi
                ),
            )
        }
        let a = &n["image"]["adjustments"];
        if self.min_ppi > 150.
            && (a["grayscale"] == true
                || num(&a["blur_mm"]) > 0.
                || num(&a["clip_radius_mm"]) > 0.
                || ["brightness", "contrast"]
                    .iter()
                    .any(|k| a[k].as_f64().unwrap_or(1.) != 1.))
        {
            self.report.issue(
                false,
                "GSL-PRE-EFFECT",
                id(n),
                "Native image adjustments rasterize at 150 ppi",
            )
        }
    }
    fn paint(&mut self, c: &Value, name: &str, node: &str) {
        if c.is_null() || c["space"] == "none" {
            return;
        }
        self.report.checks += 1;
        let channels = items(&c["channels"]);
        match c["space"].as_str() {
            Some("cmyk") => {
                let total = channels.iter().map(num).sum::<f64>();
                if total > self.max_tac + 1e-8 {
                    self.report.issue(
                        true,
                        "GSL-PRE-030",
                        node,
                        format!(
                            "CMYK ink coverage {total:.1}% on {name} exceeds {:.1}%",
                            self.max_tac
                        ),
                    )
                }
            }
            Some("rgb")
                if self.cmyk
                    && !channels.iter().all(|v| num(v) == 0.)
                    && !channels.iter().all(|v| num(v) == 255.) =>
            {
                self.report.issue(
                    false,
                    "GSL-PRE-031",
                    node,
                    format!("RGB colour on {name} in press job"),
                )
            }
            _ => (),
        }
    }
    fn text(&mut self, n: &Value) {
        let t = &n["text"];
        if text_overflows(n) {
            self.report
                .issue(true, "GSL-PRE-020", id(n), "Text exceeds its frame height")
        }
        if num(&t["missing_glyphs"]) > 0. {
            self.report
                .issue(true, "GSL-PRE-023", id(n), "Text has missing glyphs")
        }
        let families = t["font_family"].as_str().unwrap_or("Noto Sans");
        let fonts = self.fonts.get_or_insert_with(cosmic_text::FontSystem::new);
        if !families.split(',').any(|name| {
            fonts.db().faces().any(|face| {
                face.families
                    .iter()
                    .any(|(family, _)| family.eq_ignore_ascii_case(name.trim()))
            })
        }) {
            self.report.issue(
                self.strict_fonts,
                if self.strict_fonts {
                    "GSL-PRE-021"
                } else {
                    "GSL-PRE-022"
                },
                id(n),
                format!("Font family unavailable: {families}"),
            )
        }
    }
    fn code(&mut self, n: &Value, w: f64, h: f64, opacity: f64) {
        // Estimate contrast against white, including inherited transparency.
        let alpha = opacity * n["fill"]["alpha"].as_f64().unwrap_or(1.);
        let [r, g, b] = effects::rgb(&n["fill"]).unwrap_or([0; 3]).map(|channel| {
            let c = 1. - alpha * (1. - channel as f64 / 255.);
            if c <= 0.04045 {
                c / 12.92
            } else {
                ((c + 0.055) / 1.055).powf(2.4)
            }
        });
        let ratio = 1.05 / (0.05 + 0.2126 * r + 0.7152 * g + 0.0722 * b);
        if ratio < 3. {
            self.report.issue(
                ratio <= 1. + 1e-8,
                "GSL-PRE-053",
                id(n),
                format!("Estimated code contrast {ratio:.2}:1 against white"),
            )
        }
        let node = NodeAst {
            kind: n["kind"].as_str().unwrap().into(),
            id: id(n).into(),
            props: vec![Prop {
                key: "@payload".into(),
                value: n["code"]["value"].as_str().unwrap_or("").into(),
            }],
            children: vec![],
        };
        match codes::path(&node, w, h) {
            Err(msg) => self.report.issue(true, "GSL-PRE-051", id(n), msg),
            Ok((_, module, _)) => {
                let px = module * self.code_ppi / 25.4;
                if px < 2. - 1e-8 {
                    self.report.issue(
                        self.strict_sampling && px < 1. - 1e-8,
                        "GSL-PRE-052",
                        id(n),
                        format!(
                            "{px:.2} pixels per smallest feature at {} ppi",
                            self.code_ppi
                        ),
                    )
                }
            }
        }
    }
    fn visit(
        &mut self,
        n: &Value,
        offset: [f64; 2],
        bounds: [f64; 3],
        rotated: bool,
        opacity: f64,
    ) {
        if n["visible"] == false || n["opacity"].as_f64() == Some(0.) {
            return;
        }
        self.report.checks += 1;
        let opacity = opacity * n["opacity"].as_f64().unwrap_or(1.);
        let g = &n["geometry"];
        let (x, y) = (offset[0] + num(&g["x_mm"]), offset[1] + num(&g["y_mm"]));
        let [w, h] = size(g);
        let [pw, ph, b] = bounds;
        let rotated = rotated || num(&n["rotate_deg"]) != 0.;
        let kind = n["kind"].as_str().unwrap_or("");
        if !rotated
            && w > 0.
            && h > 0.
            && matches!(
                kind,
                "rect" | "ellipse" | "image" | "text" | "barcode" | "qrcode"
            )
            && (x + w <= -b || y + h <= -b || x >= pw + b || y >= ph + b)
        {
            self.report
                .issue(false, "GSL-PRE-040", id(n), "Frame lies outside page bleed")
        }
        match kind {
            "image" if w <= 0. || h <= 0. => self.report.issue(
                true,
                "GSL-PRE-012",
                id(n),
                "Image needs positive dimensions",
            ),
            "image" => self.image(n, w, h),
            "text" => self.text(n),
            "barcode" | "qrcode" => self.code(n, w, h, opacity),
            _ => (),
        }
        for key in ["stroke", "fill"] {
            self.paint(&n[key], key, id(n))
        }
        self.paint(&n["shadow"]["color"], "shadow", id(n));
        for stop in items(&n["fill_gradient"]["stops"]) {
            self.paint(&stop["color"], "gradient", id(n))
        }
        for child in items(&n["children"]) {
            self.visit(child, [x, y], bounds, rotated, opacity)
        }
    }
}

pub fn inspect(gir: &Value, base: Option<&Path>, options: &Options) -> Result<Report, String> {
    let d = &gir["document"];
    let press = profile(d);
    let pdfx = press["conformance"]
        .as_str()
        .is_some_and(|s| s.to_ascii_uppercase().contains("PDF/X"));
    let mut check = Inspector {
        root: base
            .map(Path::canonicalize)
            .transpose()
            .map_err(|e| e.to_string())?,
        sizes: HashMap::new(),
        min_ppi: options
            .min_ppi
            .or(press["minimum_effective_ppi"].as_f64())
            .unwrap_or(250.),
        max_tac: options
            .max_tac
            .or(press["max_total_ink_coverage"].as_f64())
            .unwrap_or(300.),
        strict_sampling: options.ppi.is_some(),
        code_ppi: options.ppi.or(d["preview_ppi"].as_f64()).unwrap_or(144.),
        cmyk: options.require_cmyk || pdfx,
        strict_fonts: press["font_policy"] == "embed-required",
        fonts: None,
        report: Report {
            profiles: None,
            errors: vec![],
            warnings: vec![],
            checks: 1,
            document: id(d).into(),
            profile: press["id"].as_str().unwrap_or("default-press").into(),
        },
    };
    if [check.min_ppi, check.max_tac, check.code_ppi]
        .iter()
        .any(|v| !v.is_finite() || *v <= 0.)
        || check.max_tac > 400.
    {
        return Err("Expected positive finite resolutions and ink limit up to 400%".into());
    }
    let x4 = press["conformance"]
        .as_str()
        .is_some_and(|s| s.eq_ignore_ascii_case("PDF/X-4"));
    if pdfx && !x4 {
        check.report.issue(
            true,
            "GSL-PRE-PROOF",
            id(d),
            "Native PDF supports only PDF/X-4 among PDF/X variants",
        );
    }
    match super::icc::resolve(d, press, check.root.as_deref(), x4, options.convert_cmyk) {
        Ok(profiles) => check.report.profiles = profiles,
        Err(message) => check.report.issue(true, "GSL-PRE-ICC", id(d), message),
    }
    if x4 {
        check.report.issue(
            false,
            "GSL-PRE-PDFX",
            id(d),
            "PDF/X-4 output requires independent conformance validation",
        );
    }
    let pages = items(&d["pages"]);
    if pages.is_empty()
        || options
            .page
            .is_some_and(|i| i.saturating_add(usize::from(options.include_back)) >= pages.len())
    {
        return Err("Page not found".into());
    }
    let mut alternates = HashMap::new();
    for (i, p) in pages.iter().enumerate() {
        if options
            .page
            .is_some_and(|j| i != j && !(options.include_back && i == j + 1))
        {
            continue;
        }
        let [w, h] = size(&p["trim_box"]);
        let b = num(&p["bleed_mm"]);
        check.report.checks += 1;
        if w <= 0.
            || h <= 0.
            || b < 0.
            || num(&p["safe_inset_mm"]) < 0.
            || num(&p["safe_inset_mm"]) * 2. >= w.min(h)
        {
            check.report.issue(
                true,
                "GSL-PRE-001",
                id(p),
                "Invalid trim, bleed or safe inset",
            )
        }
        let plan = super::inks::Plan::page(gir, p, check.report.profiles.is_some());
        for paint in plan.paints.values() {
            for ink in [paint.fill, paint.stroke].into_iter().flatten() {
                if let super::inks::Ink::Spot {
                    name, alternate, ..
                } = ink
                {
                    if alternates
                        .insert(name, alternate)
                        .is_some_and(|old| old != alternate)
                    {
                        check.report.issue(
                            true,
                            "GSL-PRE-INK",
                            id(p),
                            format!("Conflicting alternate colours for ink '{name}'"),
                        );
                    }
                }
            }
        }
        for msg in plan.invalid {
            check.report.issue(true, "GSL-PRE-INK", id(p), msg)
        }
        for msg in plan.unsupported {
            check.report.issue(true, "GSL-PRE-PROOF", id(p), msg)
        }
        for layer in items(&p["layers"]) {
            if layer["visible"] == false || layer["opacity"].as_f64() == Some(0.) {
                continue;
            }
            for n in items(&layer["nodes"]) {
                check.visit(
                    n,
                    [0., 0.],
                    [w, h, b],
                    false,
                    layer["opacity"].as_f64().unwrap_or(1.),
                )
            }
        }
    }
    Ok(check.report)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn report(body: &str, options: Options) -> Report {
        let source =
            format!("@version 0.8; document d {{ size:50mm 30mm; page front {{ {body} }} }}");
        let raw = crate::compile_to_gir_json(&source).unwrap();
        inspect(&serde_json::from_str(&raw).unwrap(), None, &options).unwrap()
    }

    #[test]
    fn check_visible_artwork_in_page_coordinates() {
        let r = report(
            "group shift {at:45mm 0mm;rect off {at:6mm 0mm;size:2mm 2mm;fill:#ffee33;} }
            group hidden {visible:false;image missing {size:4mm 4mm;src:asset(\"missing.png\");}}",
            Options {
                require_cmyk: true,
                ..Default::default()
            },
        );
        assert!(r.errors.is_empty());
        assert_eq!(r.warnings.len(), 2);
        assert!(r.warnings.iter().all(|w| w["node_id"] == "off"));
    }

    #[test]
    fn code_sampling_and_contrast() {
        let r = report(
            "qrcode tiny {size:3mm 3mm;data:\"hello\";fill:white;}",
            Options {
                ppi: Some(72.),
                ..Default::default()
            },
        );
        for code in ["GSL-PRE-052", "GSL-PRE-053"] {
            assert!(r.errors.iter().any(|item| item["code"] == code));
        }
    }
}
