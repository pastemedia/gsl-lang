//! Stream sampled SVG frames into a same-directory temporary GIF.
use gif::{Encoder, Frame, Repeat};
use resvg::{tiny_skia, usvg};
use std::{
    error::Error,
    fs,
    io::{BufWriter, Write},
    path::Path,
};

type Result<T> = std::result::Result<T, Box<dyn Error>>;

struct Animation<'a> {
    duration: f64,
    fps: u32,
    ppi: f64,
    variant: Option<&'a str>,
    page: Option<&'a str>,
}

impl Animation<'_> {
    fn count(&self) -> Result<u32> {
        let count = (self.duration * self.fps as f64).ceil();
        if !(1..=100).contains(&self.fps) || !(1.0..=1200.).contains(&count) {
            return Err("Expected positive duration, 1–100 fps and at most 1200 frames".into());
        }
        if !self.ppi.is_finite() || self.ppi <= 0. {
            return Err("Expected positive finite PPI".into());
        }
        Ok(count as u32)
    }

    fn dimensions(&self, mm: [f64; 2], count: u32) -> Result<[u16; 2]> {
        let px = mm.map(|v| (v * self.ppi / 25.4).round());
        if px.iter().any(|v| !(1.0..=65535.).contains(v))
            || px[0] * px[1] * count as f64 > 100_000_000.
        {
            return Err(
                "GIF requires 1–65535 pixels per axis and at most 100 million total pixels".into(),
            );
        }
        Ok(px.map(|v| v as u16))
    }

    fn delay(&self, index: u32) -> u16 {
        // Round cumulative timestamps to GIF centiseconds to avoid drift.
        let tick = |i: u32| (i as f64 * 100. / self.fps as f64).round_ties_even() as u32;
        (tick(index + 1) - tick(index)) as u16
    }

    fn encode(&self, src: &str, base: Option<&Path>, writer: impl Write) -> Result<()> {
        let count = self.count()?;
        let mut options = usvg::Options::default();
        // The native renderer has already resolved project images to data URLs.
        options.image_href_resolver.resolve_string = Box::new(|_, _| None);
        let mut fonts_loaded = false;
        let sample = |i: u32| -> Result<_> {
            let time = i as f64 / self.fps as f64;
            let doc = gsl_syntax::parse_document_with_options(src, self.variant, time)?;
            let (svg, mm) = gsl_gir::document_to_svg_frame(&doc, self.page, base)?;
            Ok((svg, self.dimensions(mm, count)?))
        };
        let (first, [w, h]) = sample(0)?;
        let mut first = Some(first);
        let mut encoder = Encoder::new(BufWriter::new(writer), w, h, &[])?;
        encoder.set_repeat(Repeat::Infinite)?;
        for i in 0..count {
            let svg = if let Some(svg) = first.take() {
                svg
            } else {
                let (svg, size) = sample(i)?;
                if size != [w, h] {
                    return Err(format!("GIF requires a fixed canvas (frame {})", i + 1).into());
                }
                svg
            };
            if !fonts_loaded && svg.contains("<text ") {
                options.fontdb_mut().load_system_fonts();
                fonts_loaded = true;
            }
            let tree = usvg::Tree::from_str(&svg, &options)?;
            let mut pixmap =
                tiny_skia::Pixmap::new(w.into(), h.into()).ok_or("Invalid raster size")?;
            pixmap.fill(tiny_skia::Color::WHITE);
            let scale = tiny_skia::Transform::from_scale(
                w as f32 / tree.size().width(),
                h as f32 / tree.size().height(),
            );
            resvg::render(&tree, scale, &mut pixmap.as_mut());
            let mut frame = Frame::from_rgba_speed(w, h, pixmap.data_mut(), 10);
            frame.delay = self.delay(i);
            encoder.write_frame(&frame)?;
        }
        encoder.into_inner()?.flush()?;
        Ok(())
    }
}

pub(super) fn run(args: &[String]) -> Result<()> {
    let input = Path::new(&args[0]).canonicalize()?;
    let mut job = Animation {
        duration: 0.,
        fps: 12,
        ppi: 96.,
        variant: None,
        page: None,
    };
    let mut output = None;
    for pair in args[1..].chunks(2) {
        let [flag, value] = pair else {
            return Err(format!("Missing value for {}", pair[0]).into());
        };
        match flag.as_str() {
            "--duration" => job.duration = value.parse()?,
            "--fps" => job.fps = value.parse()?,
            "--ppi" => job.ppi = value.parse()?,
            "--page" => job.page = Some(value),
            "--variant" => job.variant = Some(value),
            "--out" => output = Some(Path::new(value)),
            _ => return Err(format!("Unknown animation option {flag}").into()),
        }
    }
    job.count()?;
    let output = output.ok_or("Expected --out file.gif")?;
    if output.canonicalize().is_ok_and(|p| p == input) {
        return Err("Output would overwrite source".into());
    }
    let src = fs::read_to_string(&input)?;
    let dir = output
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    fs::create_dir_all(dir)?;
    let mut staging = tempfile::NamedTempFile::new_in(dir)?;
    job.encode(&src, input.parent(), staging.as_file_mut())?;
    staging.persist(output)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn centisecond_rounding_does_not_accumulate_drift() {
        for fps in 1..=100 {
            let job = Animation {
                duration: 1.,
                fps,
                ppi: 96.,
                page: None,
                variant: None,
            };
            let delays: Vec<_> = (0..fps).map(|i| job.delay(i)).collect();
            assert!(!delays.contains(&0));
            assert_eq!(delays.iter().sum::<u16>(), 100);
        }
    }

    #[test]
    fn reject_invalid_or_excessive_exports() {
        let mut job = Animation {
            duration: 0.51,
            fps: 4,
            ppi: 25.4,
            page: None,
            variant: None,
        };
        assert_eq!(job.count().unwrap(), 3);
        assert_eq!(job.dimensions([10.5, 20.5], 3).unwrap(), [11, 21]);
        assert!(job.dimensions([10000., 10000.], 2).is_err());
        assert!(job.dimensions([65536., 1.], 1).is_err());
        for duration in [0., -1., f64::NAN, f64::INFINITY, 300.1] {
            job.duration = duration;
            assert!(job.count().is_err());
        }
        job.duration = 1.;
        for fps in [0, 101] {
            job.fps = fps;
            assert!(job.count().is_err());
        }
        job.fps = 12;
        job.ppi = f64::NAN;
        assert!(job.count().is_err());
    }
}
