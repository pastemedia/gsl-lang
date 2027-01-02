//! Native multipage PDF export and print diagnostics.
mod batch;
mod color;
mod impose;
mod managed;
mod navigation;
use moxcms::RenderingIntent;
mod press;
mod separate;
mod tagged;
use gsl_gir::preflight;
use gsl_syntax::DocumentAst;
use pdf_writer::{Content, Finish, Name, Pdf, Rect, Ref};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{collections::HashMap, error::Error, fs, io::Write, path::Path};
use svg2pdf::usvg;

type Result<T> = std::result::Result<T, Box<dyn Error>>;

fn pt(mm: f64) -> f32 {
    (mm * 72. / 25.4) as f32
}

fn marks(stream: &mut Content, w: f32, h: f32, margin: f32, inset: f32) {
    stream.set_stroke_cmyk(0., 0., 0., 1.).set_line_width(0.35);
    for (x, dx) in [(inset, -1.), (w - inset, 1.)] {
        for (y, dy) in [(inset, -1.), (h - inset, 1.)] {
            let edge = inset - margin;
            stream
                .move_to(x + dx * (edge + pt(2.)), y)
                .line_to(x + dx * (edge + pt(6.)), y)
                .move_to(x, y + dy * (edge + pt(2.)))
                .line_to(x, y + dy * (edge + pt(6.)));
        }
    }
    stream.stroke();
}

struct Job<'a> {
    doc: &'a DocumentAst,
    root: Option<&'a Path>,
    gir: &'a Value,
    proof: bool,
    conversion: Option<(RenderingIntent, f64)>,
    profiles: Option<&'a gsl_gir::icc::Profiles>,
    crop: bool,
    bleed: bool,
    layout: Option<&'a impose::Plan>,
}
impl Job<'_> {
    fn render(&self, selected: Option<usize>) -> Result<Vec<u8>> {
        let mut pdf = Pdf::new();
        pdf.set_version(1, 7);
        let mut alloc = Ref::new(1);
        let catalog = alloc.bump();
        let pages = alloc.bump();
        let interactive = self.layout.is_none() && !self.profiles.is_some_and(|p| p.pdfx);
        let page_refs: Vec<_> = (0..self.doc.pages.len())
            .map(|i| {
                (self.layout.is_none() && selected.is_none_or(|s| s == i)).then(|| alloc.bump())
            })
            .collect();
        let outlines = if self.layout.is_none() {
            navigation::outline(
                &mut pdf,
                &mut alloc,
                &self.gir["document"]["pages"],
                &page_refs,
            )
        } else {
            None
        };
        let facing = self.layout.is_none()
            && selected.is_none()
            && self.doc.props.iter().any(|p| p.key == "binding-offset");
        let mut registry = press::Registry::default();
        if let Some(profiles) = self.profiles {
            managed::setup(
                &mut pdf,
                &mut alloc,
                (catalog, pages, outlines),
                profiles,
                self.gir["document"]["id"].as_str().unwrap_or("GSL"),
                self.layout,
                facing,
            );
            if let Some((intent, limit)) = self.conversion {
                registry.conversion = Some(color::Conversion::new(profiles, intent, limit)?);
            } else {
                let rgb = alloc.bump();
                pdf.icc_profile(rgb, &profiles.rgb)
                    .n(3)
                    .alternate()
                    .device_rgb();
                registry.rgb = Some(rgb);
            }
        } else {
            let mut cat = pdf.catalog(catalog);
            cat.pages(pages);
            if facing {
                cat.page_layout(pdf_writer::types::PageLayout::TwoPageRight);
            }
            if let Some(root) = outlines {
                cat.outlines(root);
            }
            if let Some(plan) = self.layout {
                plan.preferences(&mut cat, false);
            }
        }
        let mut kids = vec![];
        let mut forms = std::collections::BTreeMap::new();
        let mut options = usvg::Options::default();
        options.image_href_resolver.resolve_string = Box::new(|_, _| None);
        let mut fonts_loaded = false;
        let mut shaping_fonts = None;
        for (i, page_ref) in page_refs.iter().enumerate() {
            if selected
                .is_some_and(|j| i != j && !(self.layout.is_some_and(|l| l.duplex) && i == j + 1))
            {
                continue;
            }
            let p = &self.gir["document"]["pages"][i];
            let bleed = if self.bleed {
                p["bleed_mm"].as_f64().unwrap_or(0.)
            } else {
                0.
            };
            let (svg, [width, height]) = gsl_gir::document_to_svg_with_fonts(
                self.doc,
                Some(&i.to_string()),
                self.root,
                bleed,
                &mut shaping_fonts,
            )?;
            let margin = if self.crop && self.layout.is_none() {
                pt(8.)
            } else {
                0.
            };
            let inset = margin + pt(bleed);
            let (w, h) = (pt(width) + 2. * margin, pt(height) + 2. * margin);
            if w > 14400. || h > 14400. || w <= 2. * inset || h <= 2. * inset {
                return Err("Invalid PDF dimensions or page exceeds 200 inches".into());
            }
            if !fonts_loaded && svg.contains("<text ") {
                options.fontdb_mut().load_system_fonts();
                fonts_loaded = true;
            }
            let tree = usvg::Tree::from_str(&svg, &options)?;
            let plan = gsl_gir::inks::Plan::page(self.gir, p, self.profiles.is_some());
            let artwork = if !self.proof && (self.profiles.is_some() || !plan.paints.is_empty()) {
                press::form(&mut pdf, &mut alloc, &mut registry, &tree, &plan)?
            } else {
                let (chunk, form) = svg2pdf::to_chunk(&tree, svg2pdf::ConversionOptions::default())
                    .map_err(|e| format!("PDF conversion failed: {e:?}"))?;
                // A converted SVG owns an independent object namespace.
                let mut refs = HashMap::new();
                let chunk = chunk.renumber(|old| *refs.entry(old).or_insert_with(|| alloc.bump()));
                pdf.extend(&chunk);
                refs[&form]
            };
            if self.layout.is_some() {
                forms.insert(i, (artwork, bleed));
                continue;
            }
            let page_id = page_ref.ok_or("Missing PDF page")?;
            let links = if interactive {
                navigation::links(&mut pdf, &mut alloc, p, &page_refs, inset, h, None)?
            } else {
                vec![]
            };
            let content_id = alloc.bump();
            kids.push(page_id);
            let mut page = pdf.page(page_id);
            page.parent(pages)
                .contents(content_id)
                .media_box(Rect::new(0., 0., w, h))
                .bleed_box(Rect::new(margin, margin, w - margin, h - margin))
                .trim_box(Rect::new(inset, inset, w - inset, h - inset));
            if !links.is_empty() {
                page.annotations(links);
            }
            let name = Name(b"Artwork");
            page.resources().x_objects().pair(name, artwork);
            page.finish();
            let mut content = Content::new();
            content
                .save_state()
                .transform([pt(width), 0., 0., pt(height), margin, margin])
                .x_object(name)
                .restore_state();
            if self.crop {
                marks(&mut content, w, h, margin, inset)
            }
            pdf.stream(content_id, &content.finish());
        }
        if let Some(layout) = self.layout {
            kids = layout.write(&mut pdf, &mut alloc, pages, &forms);
        }
        pdf.pages(pages).count(kids.len() as i32).kids(kids);
        if self.profiles.is_some_and(|p| p.pdfx) {
            let id = Sha256::digest(pdf.as_bytes())[..16].to_vec();
            pdf.set_file_id((id.clone(), id));
        }
        Ok(pdf.finish())
    }
}

pub(super) fn studio(payload: &Value, root: Option<&Path>, route: &str) -> Result<Vec<u8>> {
    let source = payload["source"].as_str().ok_or("Missing source")?;
    let variant = payload["variant"].as_str().filter(|s| !s.is_empty());
    let time = payload
        .get("time")
        .map_or(Some(0.), Value::as_f64)
        .ok_or("Expected numeric time")?;
    let mut run = None;
    let doc = if route == "/api/batch"
        || (matches!(route, "/api/pdf" | "/api/layout" | "/api/preflight")
            && payload.get("batch").is_some())
    {
        if route == "/api/batch" && payload.get("impose").is_some() {
            return Err("Use /api/layout to preview imposed records".into());
        }
        let batch = batch::Batch::from_payload(
            source,
            variant,
            time,
            &payload["batch"],
            route == "/api/batch",
        )?;
        if route == "/api/batch" {
            let mut report = batch.report();
            let index = payload["page"].as_u64().unwrap_or(0) as usize;
            let gir = serde_json::from_str(&gsl_gir::validated_gir(&batch.document, source, ".")?)?;
            report["preflight"] = preflight::inspect(&gir, root, &Default::default())?.to_json();
            report["svg"] = Value::String(gsl_gir::document_to_svg_at(
                &batch.document,
                Some(&index.to_string()),
                root,
            )?);
            return Ok(serde_json::to_vec(&report)?);
        }
        if payload.get("impose").is_some() {
            run = Some(batch.run()?);
        }
        batch.document
    } else {
        gsl_syntax::parse_document_with_options(source, variant, time)?
    };
    let gir = serde_json::from_str(&gsl_gir::validated_gir(&doc, source, ".")?)?;
    if route == "/api/proof" {
        use base64::Engine;
        let proof = color::Proof {
            page: payload["page"].as_u64().unwrap_or(0) as usize,
            ppi: 144.,
            highlight: payload["highlight"] == true,
            intent: RenderingIntent::RelativeColorimetric,
        };
        let view = payload["view"].as_str().unwrap_or("proof");
        let (png, mut report) = if view == "proof" {
            let (png, mut report) = proof.render(&doc, root, &gir)?;
            report["plate_names"] = separate::names(&gir, proof.page);
            (png, report)
        } else {
            let sheets = separate::Sheets::render(
                &proof,
                &doc,
                root,
                &gir,
                None,
                payload["overprint"] != false,
            )?;
            (sheets.png(view)?, sheets.report)
        };
        report["png"] = Value::String(base64::engine::general_purpose::STANDARD.encode(png));
        return Ok(serde_json::to_vec(&report)?);
    }
    let mut options = preflight::Options::default();
    let layout = if let Some(settings) = payload.get("impose") {
        let request: impose::Options = serde_json::from_value(settings.clone())?;
        options.page = payload["page"].as_u64().map(|n| n as usize);
        let layout = request.plan(&gir, options.page, run, payload["crop"] != false, true)?;
        layout.select(&mut options);
        Some(layout)
    } else {
        None
    };
    let report = preflight::inspect(&gir, root, &options)?;
    if route == "/api/preflight" {
        return Ok(serde_json::to_vec(&report.to_json())?);
    }
    if let Some(first) = report.errors.first() {
        return Err(format!(
            "Preflight failed. {}",
            first["message"]
                .as_str()
                .unwrap_or("Check the print report")
        )
        .into());
    }
    if route == "/api/layout" {
        return Ok(serde_json::to_vec(
            &layout.ok_or("Missing imposition settings")?.summary(),
        )?);
    }
    Job {
        doc: &doc,
        root,
        gir: &gir,
        crop: preflight::profile(&gir["document"])["crop_marks"] == true,
        bleed: true,
        layout: layout.as_ref(),
        proof: false,
        conversion: None,
        profiles: report.profiles.as_ref(),
    }
    .render(options.page)
}

pub(super) fn run(args: &[String]) -> Result<bool> {
    let mut jobs = None;
    let mut chunk_size = None;
    let mut chunk_dir = None;
    let batching = args[0] == "batch";
    let (mut data, mut first, mut limit) = (None, None, None);
    let imposing = args[0] == "impose";
    let mut sheet = impose::Options::default();
    let export = args[0] == "pdf" || imposing || batching;
    let soft = args[0] == "proof";
    let separate = args[0] == "separate";
    let mut overprint = true;
    let mut highlight = false;
    let mut intent = None;
    let input = Path::new(&args[1]).canonicalize()?;
    let base = input.parent().ok_or("Missing input directory")?;
    let mut options = preflight::Options::default();
    let (mut variant, mut time, mut page, mut output) = (None, None, None, None);
    let (mut json, mut proof, mut bleed, mut crop) = (false, false, true, None);
    let mut validator = None;
    let (mut tagged, mut ua, mut language, mut title, mut ua_validator) =
        (false, false, None, None, None);
    let mut flags = args[2..].iter();
    while let Some(flag) = flags.next() {
        let mut value = || {
            flags
                .next()
                .map(String::as_str)
                .ok_or_else(|| format!("Expected value for {flag}"))
        };
        match flag.as_str() {
            "--data" if batching || imposing => data = Some(Path::new(value()?)),
            "--start" if batching || imposing => first = Some(value()?.parse()?),
            "--limit" if batching || imposing => limit = Some(value()?.parse()?),
            "--jobs" if batching => jobs = Some(value()?.parse::<usize>()?),
            "--chunk-size" if batching => chunk_size = Some(value()?.parse::<usize>()?),
            "--out-dir" if batching => chunk_dir = Some(Path::new(value()?)),
            "--bleed" if batching => bleed = true,
            "--order" if imposing => {
                sheet.order = Some(match value()? {
                    "sequential" => impose::Order::Sequential,
                    "cut-and-stack" => impose::Order::CutAndStack,
                    _ => return Err("Expected sequential or cut-and-stack".into()),
                })
            }
            "--mode" if imposing => sheet.mode = Some(value()?.into()),
            "--sheet" if imposing => sheet.sheet = Some(value()?.into()),
            "--duplex" if imposing => sheet.duplex = true,
            "--flip" if imposing => sheet.flip = Some(value()?.into()),
            "--optimize" if imposing => sheet.optimize = true,
            "--copies" if imposing => sheet.copies = Some(value()?.parse()?),
            "--gutter" if imposing => sheet.gutter = Some(value()?.parse()?),
            "--margin" if imposing => sheet.margin = Some(value()?.parse()?),
            "--back-offset-x" if imposing => sheet.offset[0] = value()?.parse()?,
            "--back-offset-y" if imposing => sheet.offset[1] = value()?.parse()?,
            "--creep" if imposing => sheet.creep = value()?.parse()?,
            "--variant" => variant = Some(value()?),
            "--time" => time = Some(value()?.parse()?),
            "--page" if !batching => page = Some(value()?),
            "--no-overprint" if separate => overprint = false,
            "--tac-limit" if separate => options.max_tac = Some(value()?.parse()?),
            "--out-dir" if separate => output = Some(Path::new(value()?)),
            "--min-ppi" if !soft && !separate => options.min_ppi = Some(value()?.parse()?),
            "--max-tac" if !soft => options.max_tac = Some(value()?.parse()?),
            "--ppi" => options.ppi = Some(value()?.parse()?),
            "--require-cmyk" if !soft && !separate => options.require_cmyk = true,
            "--json" if !export || imposing || batching => json = true,
            "--convert-cmyk" if export => options.convert_cmyk = true,
            "--gamut-warning" if soft => highlight = true,
            "--intent" if soft || export || separate => {
                intent = Some(match value()? {
                    "perceptual" => RenderingIntent::Perceptual,
                    "relative-colorimetric" => RenderingIntent::RelativeColorimetric,
                    "absolute-colorimetric" => RenderingIntent::AbsoluteColorimetric,
                    "saturation" => RenderingIntent::Saturation,
                    _ => return Err("Unknown rendering intent".into()),
                })
            }
            "--out" if export || soft => output = Some(Path::new(value()?)),
            "--tagged" if args[0] == "pdf" => tagged = true,
            "--pdf-ua" if args[0] == "pdf" => ua = true,
            "--language" if args[0] == "pdf" => language = Some(value()?),
            "--title" if args[0] == "pdf" => title = Some(value()?),
            "--ua-validator" if args[0] == "pdf" => ua_validator = Some(value()?),
            "--proof" if export => proof = true,
            "--pdfx-validator" if export => validator = Some(value()?),
            "--no-bleed" if export => bleed = false,
            "--crop-marks" if export => crop = Some(true),
            "--no-crop-marks" if export => crop = Some(false),
            _ => return Err(format!("Unknown print option {flag}").into()),
        }
    }
    tagged |= ua;
    if (ua_validator.is_some() && !ua) || (!tagged && (language.is_some() || title.is_some())) {
        return Err(
            "Use --ua-validator with --pdf-ua and --language/--title with tagged output".into(),
        );
    }
    if tagged
        && (validator.is_some()
            || options.convert_cmyk
            || proof
            || page.is_some()
            || crop == Some(true))
    {
        return Err(
            "Tagged output requires a complete reader PDF without print or proof options".into(),
        );
    }
    let src = fs::read_to_string(&input)?;
    if export && ((intent.is_some() && !options.convert_cmyk) || (options.convert_cmyk && proof)) {
        return Err("PDF --intent requires --convert-cmyk, which conflicts with --proof".into());
    }
    let intent = intent.unwrap_or(RenderingIntent::RelativeColorimetric);
    if output.is_some_and(|out| out.canonicalize().is_ok_and(|p| p == input)) {
        return Err("Output would overwrite input".into());
    }
    let write_pdf = |doc: &DocumentAst,
                     gir: &Value,
                     options: &preflight::Options,
                     layout: Option<&impose::Plan>,
                     output: Option<&Path>|
     -> Result<bool> {
        let report = preflight::inspect(gir, Some(base), options)?;
        if json && !imposing && !batching {
            println!("{}", report.to_json())
        } else {
            for d in report.errors.iter().chain(&report.warnings) {
                eprintln!(
                    "{} {} [{}] {}",
                    if proof && d["code"] == "GSL-PRE-PROOF" {
                        "warning"
                    } else {
                        d["severity"].as_str().unwrap()
                    },
                    d["code"].as_str().unwrap(),
                    d["node_id"].as_str().unwrap(),
                    d["message"].as_str().unwrap()
                )
            }
            if !export {
                println!(
                    "{} error(s), {} warning(s)",
                    report.errors.len(),
                    report.warnings.len()
                )
            }
        }
        if report
            .errors
            .iter()
            .any(|e| !proof || e["code"] != "GSL-PRE-PROOF")
        {
            if export && report.errors.iter().any(|e| e["code"] == "GSL-PRE-PROOF") {
                eprintln!("Use --proof only for an RGB proof without separations or conformance.")
            }
            return Ok(false);
        }
        if !export {
            return Ok(true);
        }
        let out = output.ok_or("Expected --out file.pdf")?;
        let job = Job {
            doc,
            gir,
            root: Some(base),
            layout,
            bleed,
            proof,
            conversion: options.convert_cmyk.then(|| {
                (
                    intent,
                    options
                        .max_tac
                        .or(preflight::profile(&gir["document"])["max_total_ink_coverage"].as_f64())
                        .unwrap_or(300.),
                )
            }),
            profiles: if proof {
                None
            } else {
                report.profiles.as_ref()
            },
            crop: crop.unwrap_or(preflight::profile(&gir["document"])["crop_marks"] == true),
        };
        if tagged {
            let bytes = tagged::render(
                &job,
                language.ok_or("Tagged output requires --language")?,
                title.unwrap_or(&doc.id),
                ua,
            )?;
            publish_checked(out, &bytes, ".pdf", ua, |path| {
                if ua {
                    tagged::validate(ua_validator.unwrap_or("verapdf"), path)?;
                }
                Ok(())
            })?;
            return Ok(true);
        }
        if validator.is_some() && !job.profiles.is_some_and(|p| p.pdfx) {
            return Err("--pdfx-validator requires a PDF/X-4 job without --proof".into());
        }
        let bytes = job.render(options.page)?;
        publish(out, &bytes, validator, ".pdf")?;
        Ok(true)
    };
    let mut batch_report = None;
    let mut run = None;
    let (doc, gir) = if batching || data.is_some() || first.is_some() || limit.is_some() {
        if input.extension().is_some_and(|s| s == "gir") {
            return Err("Batch requires a GSL source template".into());
        }
        let path = data
            .ok_or("Expected --data records.csv or records.json")?
            .canonicalize()?;
        if output.is_some_and(|out| out.canonicalize().is_ok_and(|p| p == path)) {
            return Err("Output would overwrite dataset".into());
        }
        let is_json = path
            .extension()
            .is_some_and(|s| s.eq_ignore_ascii_case("json"));
        if chunk_size.is_some() || chunk_dir.is_some() || jobs.is_some() {
            let jobs = jobs.unwrap_or(1);
            let size = chunk_size.ok_or("Expected --chunk-size n")?;
            let dir = chunk_dir.ok_or("Expected --out-dir for chunked export")?;
            if output.is_some() || dir.try_exists()? {
                return Err("Use a new --out-dir without --out for chunked export".into());
            }
            let parent = dir
                .parent()
                .filter(|p| !p.as_os_str().is_empty())
                .unwrap_or(Path::new("."));
            fs::create_dir_all(parent)?;
            let staged = tempfile::tempdir_in(parent)?;
            let mut template = gsl_syntax::BatchTemplate::parse(&src, variant, time.unwrap_or(0.))?;
            let (mut files, mut records, mut pages) = (0usize, 0usize, 0usize);
            let available = batch::render_parts(
                jobs,
                |send| {
                    batch::Batch::chunks(
                        &mut template,
                        fs::File::open(path)?,
                        is_json,
                        (first.unwrap_or(1), limit),
                        size,
                        |part| {
                            files += 1;
                            records += part.records;
                            pages += part.document.pages.len();
                            send(files, part)
                        },
                    )
                },
                |index, part| {
                    let out = staged.path().join(format!("part-{index:08}.pdf"));
                    let gir =
                        serde_json::from_str(&gsl_gir::validated_gir(&part.document, &src, ".")?)?;
                    if !write_pdf(&part.document, &gir, &options, None, Some(&out))? {
                        return Err(
                            format!("Preflight failed starting at record {}", part.first).into(),
                        );
                    }
                    Ok(())
                },
            )?;
            if dir.try_exists()? {
                return Err("Output directory already exists".into());
            }
            fs::rename(staged.path(), dir)?;
            if json {
                println!(
                    "{}",
                    serde_json::json!({"files":files,"pages":pages,"records":records,"available_records":available,"first_record":first.unwrap_or(1),"chunk_size":size,"jobs":jobs})
                );
            } else {
                println!("{records} records · {pages} pages · {files} PDF files");
            }
            return Ok(true);
        }
        let batch = batch::Batch::compile(
            &src,
            variant,
            time.unwrap_or(0.),
            fs::File::open(path)?,
            is_json,
            first.unwrap_or(1),
            limit,
        )?;
        if imposing {
            run = Some(batch.run()?);
        } else {
            batch_report = Some(batch.report());
        }
        let doc = batch.document;
        let gir = serde_json::from_str(&gsl_gir::validated_gir(&doc, &src, ".")?)?;
        (doc, gir)
    } else if input.extension().is_some_and(|s| s == "gir") {
        if variant.is_some() || time.is_some() {
            return Err("Variant and time require GSL source".into());
        }
        let gir = serde_json::from_str(&src)?;
        (gsl_gir::document_from_gir(&gir)?, gir)
    } else {
        let mut doc = gsl_syntax::parse_document_with_options(&src, variant, time.unwrap_or(0.))?;
        if tagged {
            gsl_syntax::expand_reader_tables(&mut doc)?;
        }
        let gir = serde_json::from_str(&gsl_gir::validated_gir(&doc, &src, ".")?)?;
        (doc, gir)
    };
    if let Some(sel) = page {
        options.page = Some(
            sel.parse::<usize>()
                .ok()
                .or_else(|| doc.pages.iter().position(|p| p.id == sel))
                .ok_or("Unknown page")?,
        );
    }
    if soft || separate {
        let proof = color::Proof {
            page: options.page.unwrap_or(0),
            ppi: options.ppi.unwrap_or(if separate { 150. } else { 144. }),
            highlight,
            intent,
        };
        if separate {
            let out = output.ok_or("Expected --out-dir plates")?;
            let sheets = separate::Sheets::render(
                &proof,
                &doc,
                Some(base),
                &gir,
                options.max_tac,
                overprint,
            )?;
            sheets.save(out)?;
            if json {
                println!("{}", sheets.report)
            } else {
                println!(
                    "Peak TAC {:.2}% · {} pixels over limit · {}",
                    sheets.report["max_tac_percent"].as_f64().unwrap(),
                    sheets.report["tac_exceeded_pixels"],
                    out.display()
                );
            }
            return Ok(true);
        }
        let out = output.ok_or("Expected --out proof.png")?;
        let (bytes, report) = proof.render(&doc, Some(base), &gir)?;
        publish(out, &bytes, None, ".png")?;
        if json {
            println!("{report}")
        } else {
            println!(
                "Estimated gamut shift (ΔE76 > 5): {:.2}% of pixels",
                report["out_of_gamut_percent"].as_f64().unwrap()
            );
        }
        return Ok(true);
    }
    let layout = if imposing {
        let plan = sheet.plan(&gir, options.page, run, crop.unwrap_or(true), bleed)?;
        plan.select(&mut options);
        Some(plan)
    } else {
        None
    };
    if !write_pdf(&doc, &gir, &options, layout.as_ref(), output)? {
        return Ok(false);
    }
    if let Some(summary) = batch_report {
        if json {
            println!("{summary}")
        } else {
            println!(
                "{} records · {} PDF pages",
                summary["records"], summary["pages"]
            );
        }
    }
    if let Some(layout) = layout {
        if json {
            println!("{}", layout.summary())
        } else {
            println!("{}", layout.description())
        }
    }
    Ok(true)
}

fn publish(out: &Path, bytes: &[u8], validator: Option<&str>, suffix: &str) -> Result<()> {
    publish_checked(out, bytes, suffix, validator.is_some(), |path| {
        if let Some(checker) = validator {
            let status = std::process::Command::new(checker).arg(path).status()?;
            if !status.success() {
                return Err(format!("PDF/X-4 validator rejected the staged PDF ({status})").into());
            }
        }
        Ok(())
    })
}

fn publish_checked(
    out: &Path,
    bytes: &[u8],
    suffix: &str,
    validated: bool,
    check: impl FnOnce(&Path) -> Result<()>,
) -> Result<()> {
    let dir = out
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    fs::create_dir_all(dir)?;
    let mut tmp = tempfile::Builder::new().suffix(suffix).tempfile_in(dir)?;
    tmp.write_all(bytes)?;
    tmp.flush()?;
    check(tmp.path())?;
    if validated && fs::read(tmp.path())? != bytes {
        return Err("PDF validator modified the staged PDF".into());
    }
    tmp.persist(out)?;
    Ok(())
}
