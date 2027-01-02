use super::{interchange, prop_val, NodeAst};
use base64::{engine::general_purpose::STANDARD, Engine};
use image::{
    imageops, metadata::Orientation, DynamicImage, ImageDecoder, ImageFormat, ImageReader,
    RgbaImage,
};
use std::{io::Cursor, path::Path};

const PX_PER_MM: f64 = 150. / 25.4;
const MAX_PIXELS: u64 = 89_478_485; // Match Pillow's default image frame limit.

pub(super) fn embed(
    node: &NodeAst,
    base: Option<&Path>,
    width: f64,
    height: f64,
) -> Result<(String, String), String> {
    let fail = |reason: &str| format!("Image '{}': {reason}", node.id);
    let root = base
        .ok_or_else(|| fail("requires a project directory"))?
        .canonicalize()
        .map_err(|_| fail("missing project directory"))?;
    let src = prop_val(node, "@image")
        .or_else(|| interchange::asset(prop_val(node, "src")))
        .ok_or_else(|| fail("expected asset source"))?;
    let file = root
        .join(src)
        .canonicalize()
        .map_err(|_| fail("missing asset"))?;
    if Path::new(src).is_absolute() || !file.starts_with(&root) || !file.is_file() {
        return Err(fail("expected a project file"));
    }
    let bytes = std::fs::read(file).map_err(|_| fail("could not read asset"))?;
    let mime = if bytes.starts_with(b"\x89PNG\r\n\x1a\n") {
        "png"
    } else if bytes.starts_with(&[255, 216, 255]) {
        "jpeg"
    } else {
        return Err(fail("only PNG and JPEG are supported"));
    };
    let fit = prop_val(node, "fit").unwrap_or("contain");
    let mode = match fit {
        "contain" => "meet",
        "cover" => "slice",
        "stretch" | "fill" => "none",
        _ => return Err(fail("unsupported fit")),
    };
    let mut ax = 1;
    let mut ay = 1;
    let anchor = prop_val(node, "crop-anchor").unwrap_or("center");
    let position = anchor
        .strip_suffix('%')
        .map(|raw| {
            raw.trim()
                .parse::<f64>()
                .ok()
                .filter(|p| (0.0..=100.).contains(p))
                .map(|p| p / 100.)
                .ok_or_else(|| fail("invalid crop percentage"))
        })
        .transpose()?;
    for part in anchor.split('-') {
        match part {
            "left" => ax = 0,
            "right" => ax = 2,
            "top" => ay = 0,
            "bottom" => ay = 2,
            _ => (),
        }
    }

    let effects = Effects::parse(node).map_err(|e| fail(&e))?;
    let names = ["Min", "Mid", "Max"];
    let aspect = if mode == "none" {
        "none".into()
    } else {
        format!("x{}Y{} {mode}", names[ax], names[ay])
    };
    let sample = effects.active() || position.is_some();
    let alignment = position.map_or((ax as f64 / 2., ay as f64 / 2.), |p| (p, p));
    let mut decoder = ImageReader::new(Cursor::new(bytes.as_slice()))
        .with_guessed_format()
        .map_err(|e| fail(&e.to_string()))?
        .into_decoder()
        .map_err(|e| fail(&e.to_string()))?;
    let orientation = decoder.orientation().map_err(|e| fail(&e.to_string()))?;
    let (bytes, mime, aspect) = if sample || orientation != Orientation::NoTransforms {
        let (sw, sh) = decoder.dimensions();
        check_size(sw, sh).map_err(|e| fail(&e))?;
        let size = (
            (width * PX_PER_MM).round_ties_even().max(1.) as u32,
            (height * PX_PER_MM).round_ties_even().max(1.) as u32,
        );
        if sample {
            check_size(size.0, size.1).map_err(|e| fail(&e))?;
        }
        let mut source = DynamicImage::from_decoder(decoder).map_err(|e| fail(&e.to_string()))?;
        source.apply_orientation(orientation);
        let (frame, aspect) = if sample {
            let mut frame =
                fitted(source.into_rgba8(), size, fit, alignment).map_err(|e| fail(&e))?;
            effects.apply(&mut frame);
            (frame, "none".into())
        } else {
            // Normalize EXIF once at source resolution. SVG still handles fitting.
            (source.into_rgba8(), aspect)
        };
        let mut png = Cursor::new(Vec::new());
        frame
            .write_to(&mut png, ImageFormat::Png)
            .map_err(|e| fail(&e.to_string()))?;
        (png.into_inner(), "png", aspect)
    } else {
        drop(decoder);
        (bytes, mime, aspect)
    };
    Ok((
        format!("data:image/{mime};base64,{}", STANDARD.encode(bytes)),
        aspect,
    ))
}

pub(super) fn check_size(w: u32, h: u32) -> Result<(), String> {
    if w == 0 || h == 0 || u64::from(w) * u64::from(h) > MAX_PIXELS {
        return Err(format!("invalid or oversized image dimensions {w} x {h}"));
    }
    Ok(())
}

fn fitted(
    source: RgbaImage,
    (w, h): (u32, u32),
    fit: &str,
    (ax, ay): (f64, f64),
) -> Result<RgbaImage, String> {
    let (sw, sh) = source.dimensions();
    let offset = |space: u32, anchor: f64| (space as f64 * anchor).round_ties_even() as u32;
    let sx = w as f64 / sw as f64;
    let sy = h as f64 / sh as f64;
    // Crop before resizing to avoid allocating an oversized cover intermediate.
    let (cw, ch, dw, dh) = match fit {
        "cover" => {
            let scale = sx.max(sy);
            (
                (w as f64 / scale).round().max(1.) as u32,
                (h as f64 / scale).round().max(1.) as u32,
                w,
                h,
            )
        }
        "contain" => {
            let scale = sx.min(sy);
            (
                sw,
                sh,
                (sw as f64 * scale).round_ties_even().max(1.) as u32,
                (sh as f64 * scale).round_ties_even().max(1.) as u32,
            )
        }
        _ => (sw, sh, w, h),
    };
    check_size(cw, dh)?; // Vertical sampling pass.
    let mut pixels = if (sw, sh) == (cw, ch) {
        source
    } else {
        let crop = imageops::crop_imm(&source, offset(sw - cw, ax), offset(sh - ch, ay), cw, ch)
            .to_image();
        drop(source);
        crop
    };
    if (cw, ch) != (dw, dh) {
        // Resample in premultiplied alpha to avoid bleeding transparent colors.
        for p in pixels.pixels_mut() {
            for i in 0..3 {
                p[i] = ((p[i] as u16 * p[3] as u16 + 127) / 255) as u8;
            }
        }
        pixels = imageops::resize(&pixels, dw, dh, imageops::Lanczos3);
        for p in pixels.pixels_mut().filter(|p| p[3] != 0) {
            for i in 0..3 {
                p[i] = (p[i] as f64 * 255. / p[3] as f64).round() as u8;
            }
        }
    }
    if (dw, dh) == (w, h) {
        return Ok(pixels);
    }
    let mut frame = RgbaImage::new(w, h);
    imageops::replace(
        &mut frame,
        &pixels,
        offset(w - dw, ax).into(),
        offset(h - dh, ay).into(),
    );
    Ok(frame)
}

struct Effects {
    grayscale: bool,
    brightness: f64,
    contrast: f64,
    blur: f64,
    radius: f64,
}

impl Effects {
    fn parse(node: &NodeAst) -> Result<Self, String> {
        let factor = |key| {
            let raw = prop_val(node, key).unwrap_or("1").trim();
            let (value, divisor) = raw.strip_suffix('%').map_or((raw, 1.), |s| (s, 100.));
            value
                .parse::<f64>()
                .ok()
                .map(|n| n / divisor)
                .filter(|n| (0.0..=3.0).contains(n))
                .ok_or_else(|| format!("invalid {key}"))
        };
        let pixels = |key| {
            super::svg_length(prop_val(node, key).unwrap_or("0"))
                .map(|n| n * PX_PER_MM)
                .filter(|n| n.is_finite() && *n >= 0.)
                .ok_or_else(|| format!("invalid {key}"))
        };
        Ok(Self {
            grayscale: match prop_val(node, "grayscale").unwrap_or("false") {
                "true" => true,
                "false" => false,
                _ => return Err("invalid grayscale".into()),
            },
            brightness: factor("brightness")?,
            contrast: factor("contrast")?,
            blur: pixels("blur")?,
            radius: pixels("clip-radius")?,
        })
    }

    fn active(&self) -> bool {
        self.grayscale
            || (self.brightness - 1.).abs() > 1e-4
            || (self.contrast - 1.).abs() > 1e-4
            || self.blur > 0.
            || self.radius > 0.
    }

    fn apply(&self, frame: &mut RgbaImage) {
        let (w, h) = frame.dimensions();
        // Pillow uses rounded Rec. 601 luminance and truncates blend results.
        let luma = |p: &[u8]| {
            ((19595 * u32::from(p[0]) + 38470 * u32::from(p[1]) + 7471 * u32::from(p[2]) + 32768)
                >> 16) as u8
        };
        let mut rgb = image::RgbImage::from_fn(w, h, |x, y| {
            let p = frame.get_pixel(x, y);
            let color = if self.grayscale {
                [luma(&p.0); 3]
            } else {
                [p[0], p[1], p[2]]
            };
            image::Rgb(color.map(|v| (v as f64 * self.brightness) as u8))
        });
        if (self.contrast - 1.).abs() > 1e-4 {
            let sum: u64 = rgb.pixels().map(|p| u64::from(luma(&p.0))).sum();
            let mean = (sum as f64 / (w * h) as f64).round();
            for v in rgb.as_mut() {
                *v = (mean + (*v as f64 - mean) * self.contrast) as u8;
            }
        }
        if self.blur > 0. {
            let sigma = self.blur.clamp(0.5, w.max(h) as f64);
            // Use the Gaussian kernel for small radii where box filters lose precision.
            rgb = if sigma < 3. {
                imageops::blur(&rgb, sigma as f32)
            } else {
                imageops::fast_blur(&rgb, sigma as f32)
            };
        }
        let radius = self.radius.min(w.min(h) as f64 / 2.);
        for (x, y, p) in frame.enumerate_pixels_mut() {
            p.0[..3].copy_from_slice(&rgb.get_pixel(x, y).0);
            if radius > 0. {
                let dx = (radius - x.min(w - 1 - x) as f64 - 0.5).max(0.);
                let dy = (radius - y.min(h - 1 - y) as f64 - 0.5).max(0.);
                if dx * dx + dy * dy > radius * radius {
                    p[3] = 0;
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use image::Rgba;

    #[test]
    fn contrast_uses_brightness_adjusted_mean_and_preserves_alpha() {
        let mut frame = RgbaImage::from_fn(2, 1, |x, _| {
            if x == 0 {
                Rgba([255, 0, 0, 128])
            } else {
                Rgba([0, 0, 255, 255])
            }
        });
        Effects {
            grayscale: true,
            brightness: 0.5,
            contrast: 0.,
            blur: 0.,
            radius: 0.,
        }
        .apply(&mut frame);
        assert_eq!(frame[(0, 0)].0, [26, 26, 26, 128]);
        assert_eq!(frame[(1, 0)].0, [26, 26, 26, 255]);
    }

    #[test]
    fn blur_preserves_alpha_and_clipping_only_removes_coverage() {
        let mut frame = RgbaImage::from_fn(15, 15, |x, _| {
            Rgba([if x < 7 { 0 } else { 255 }, 0, 0, 128])
        });
        Effects {
            grayscale: false,
            brightness: 1.,
            contrast: 1.,
            blur: 1.,
            radius: 5.,
        }
        .apply(&mut frame);
        assert_eq!(frame[(0, 0)][3], 0);
        assert_eq!(frame[(7, 7)][3], 128);
        assert!((1..255).contains(&frame[(7, 7)][0]));
    }
}
