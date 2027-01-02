//! ICC transforms for process output and display proofs.
use super::{usvg, DocumentAst, Path, Result};
use gsl_gir::icc::Profiles;
use moxcms::{ColorProfile, Layout, RenderingIntent, Transform8BitExecutor, TransformOptions};
use resvg::tiny_skia;
use serde_json::{json, Value};
use std::sync::Arc;

pub(super) struct Conversion {
    forward: Arc<Transform8BitExecutor>,
    limit: f64,
}

pub(super) fn profiles(p: &Profiles) -> Result<(ColorProfile, ColorProfile)> {
    let output = &p.output.as_ref().ok_or("Missing CMYK output profile")?.0;
    Ok((
        ColorProfile::new_from_slice(&p.rgb)?,
        ColorProfile::new_from_slice(output)?,
    ))
}

pub(super) fn options(intent: RenderingIntent) -> TransformOptions {
    TransformOptions {
        rendering_intent: intent,
        ..Default::default()
    }
}

impl Conversion {
    pub fn new(p: &Profiles, intent: RenderingIntent, limit: f64) -> Result<Self> {
        let (rgb, press) = profiles(p)?;
        // moxcms uses the four-channel Rgba layout for packed CMYK.
        let forward =
            rgb.create_transform_8bit(Layout::Rgb, &press, Layout::Rgba, options(intent))?;
        Ok(Self { forward, limit })
    }

    pub fn convert(&self, rgb: &[u8], cmyk: &mut [u8]) -> Result<()> {
        self.forward.transform(rgb, cmyk)?;
        if cmyk
            .as_chunks::<4>()
            .0
            .iter()
            .any(|p| p.iter().map(|&v| v as u16).sum::<u16>() as f64 * 100. > self.limit * 255.)
        {
            return Err(format!("Converted ink coverage exceeds {}%", self.limit).into());
        }
        Ok(())
    }
}

// CIELAB relative to D65. Both sides of the comparison are display sRGB.
fn lab(pixel: &[u8]) -> [f32; 3] {
    let [r, g, b] = [pixel[0], pixel[1], pixel[2]].map(|v| {
        let x = v as f32 / 255.;
        if x <= 0.04045 {
            x / 12.92
        } else {
            ((x + 0.055) / 1.055).powf(2.4)
        }
    });
    let f = |t: f32| {
        if t > 216. / 24389. {
            t.cbrt()
        } else {
            (841. / 108.) * t + 4. / 29.
        }
    };
    let x = f((0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047);
    let y = f(0.2126729 * r + 0.7151522 * g + 0.072175 * b);
    let z = f((0.0193339 * r + 0.119192 * g + 0.9503041 * b) / 1.08883);
    [116. * y - 16., 500. * (x - y), 200. * (y - z)]
}

pub(super) struct Proof {
    pub page: usize,
    pub ppi: f64,
    pub highlight: bool,
    pub intent: RenderingIntent,
}

impl Proof {
    pub(super) fn scene(
        &self,
        doc: &DocumentAst,
        root: Option<&Path>,
        gir: &Value,
    ) -> Result<(Profiles, usvg::Tree, [u32; 2], tiny_skia::Transform)> {
        let d = &gir["document"];
        if self.page >= doc.pages.len() {
            return Err("Page not found".into());
        }
        let p = gsl_gir::icc::resolve(d, gsl_gir::preflight::profile(d), root, false, true)?
            .ok_or("Missing ICC profiles")?;
        let (svg, [w, h]) =
            gsl_gir::document_to_svg_with_bleed(doc, Some(&self.page.to_string()), root, 0.)?;
        let [w, h] = [w, h].map(|mm| (mm * self.ppi / 25.4).round() as u32);
        if !self.ppi.is_finite() || w == 0 || h == 0 || w as u64 * h as u64 > 25_000_000 {
            return Err("Invalid proof resolution or page exceeds 25 megapixels".into());
        }
        let mut opts = usvg::Options::default();
        opts.image_href_resolver.resolve_string = Box::new(|_, _| None);
        if svg.contains("<text ") {
            opts.fontdb_mut().load_system_fonts();
        }
        let tree = usvg::Tree::from_str(&svg, &opts)?;
        let scale = tiny_skia::Transform::from_scale(
            w as f32 / tree.size().width(),
            h as f32 / tree.size().height(),
        );
        Ok((p, tree, [w, h], scale))
    }

    pub fn render(
        &self,
        doc: &DocumentAst,
        root: Option<&Path>,
        gir: &Value,
    ) -> Result<(Vec<u8>, Value)> {
        let (p, tree, [w, h], scale) = self.scene(doc, root, gir)?;
        let mut pix = tiny_skia::Pixmap::new(w, h).ok_or("Invalid proof dimensions")?;
        pix.fill(tiny_skia::Color::WHITE);
        resvg::render(&tree, scale, &mut pix.as_mut());

        let (working, printer) = profiles(&p)?;
        let display = ColorProfile::new_srgb();
        let direct = working.create_transform_8bit(
            Layout::Rgb,
            &display,
            Layout::Rgb,
            options(RenderingIntent::RelativeColorimetric),
        )?;
        let back = printer.create_transform_8bit(
            Layout::Rgba,
            &display,
            Layout::Rgb,
            options(self.intent),
        )?;
        let forward = working.create_transform_8bit(
            Layout::Rgb,
            &printer,
            Layout::Rgba,
            options(self.intent),
        )?;
        let mut count = 0u64;
        let mut src = vec![0; 3 * w as usize];
        let mut original = src.clone();
        let mut proof = src.clone();
        let mut ink = vec![0; 4 * w as usize];
        for row in pix.data_mut().chunks_exact_mut(4 * w as usize) {
            for (dest, pixel) in src
                .as_chunks_mut::<3>()
                .0
                .iter_mut()
                .zip(row.as_chunks::<4>().0.iter())
            {
                dest.copy_from_slice(&pixel[..3]);
            }
            direct.transform(&src, &mut original)?;
            forward.transform(&src, &mut ink)?;
            back.transform(&ink, &mut proof)?;
            for ((pixel, a), b) in row
                .as_chunks_mut::<4>()
                .0
                .iter_mut()
                .zip(original.as_chunks::<3>().0.iter())
                .zip(proof.as_chunks::<3>().0.iter())
            {
                let changed = a != b
                    && lab(a)
                        .into_iter()
                        .zip(lab(b))
                        .map(|(x, y)| (x - y).powi(2))
                        .sum::<f32>()
                        > 25.;
                count += u64::from(changed);
                pixel[..3].copy_from_slice(if changed && self.highlight {
                    &[255, 0, 255]
                } else {
                    b
                });
            }
        }
        let total = w as u64 * h as u64;
        let report = json!({"page":self.page,"width":w,"height":h,"ppi":self.ppi,
            "intent":match self.intent {
                RenderingIntent::RelativeColorimetric=>"relative-colorimetric",
                RenderingIntent::Perceptual=>"perceptual",
                RenderingIntent::AbsoluteColorimetric=>"absolute-colorimetric",
                RenderingIntent::Saturation=>"saturation"
            },
            "profile":p.output.as_ref().map(|(_,name)|name),"total_pixels":total,
            "out_of_gamut_pixels":count,"out_of_gamut_percent":100.*count as f64/total as f64,
            "delta_e76_threshold":5,"highlighted":self.highlight});
        Ok((pix.encode_png()?, report))
    }
}
