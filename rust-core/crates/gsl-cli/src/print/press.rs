//! Draw the normalized SVG geometry using the original, independently resolved
//! fill and stroke channels. Never infer an ink from a preview RGB triplet.
use super::{usvg, Content, Name, Pdf, Rect, Ref, Result};
use gsl_gir::inks::{Ink, Paints, Plan};
use pdf_writer::{
    types::{LineCapStyle, LineJoinStyle, OverprintMode},
    Filter,
};
use std::{
    collections::{BTreeMap, HashSet},
    io::Write,
};
use usvg::tiny_skia_path::{PathSegment, Point, Transform};

fn matrix(t: Transform) -> [f32; 6] {
    [t.sx, t.ky, t.kx, t.sy, t.tx, t.ty]
}

fn path(c: &mut Content, p: &usvg::Path, t: Transform) {
    let point = |mut p: Point| {
        t.map_point(&mut p);
        p
    };
    let mut prev = Point::default();
    for segment in p.data().segments() {
        match segment {
            PathSegment::MoveTo(p) => {
                prev = point(p);
                c.move_to(prev.x, prev.y);
            }
            PathSegment::LineTo(p) => {
                prev = point(p);
                c.line_to(prev.x, prev.y);
            }
            PathSegment::CubicTo(a, b, p) => {
                let (a, b) = (point(a), point(b));
                prev = point(p);
                c.cubic_to(a.x, a.y, b.x, b.y, prev.x, prev.y);
            }
            PathSegment::QuadTo(q, p) => {
                let (q, p) = (point(q), point(p));
                let control =
                    |v: Point| Point::from_xy((v.x + 2. * q.x) / 3., (v.y + 2. * q.y) / 3.);
                let a = control(prev);
                let b = control(p);
                c.cubic_to(a.x, a.y, b.x, b.y, p.x, p.y);
                prev = p;
            }
            PathSegment::Close => {
                c.close_path();
            }
        }
    }
}

#[derive(Default)]
pub(super) struct Registry {
    pub(super) conversion: Option<super::color::Conversion>,
    pub(super) rgb: Option<Ref>,
    spots: BTreeMap<String, (Ref, [f32; 4])>,
    overprint: Option<Ref>,
}

struct Writer<'a, 'b> {
    pdf: &'a mut Pdf,
    alloc: &'a mut Ref,
    registry: &'a mut Registry,
    plan: &'a Plan<'b>,
    spaces: BTreeMap<String, Ref>,
    images: Vec<(String, Ref)>,
    used: HashSet<String>,
    c: Content,
}

impl Writer<'_, '_> {
    fn paint(&mut self, ink: Option<Ink>, preview: &usvg::Paint, stroke: bool) -> Result<()> {
        let c = &mut self.c;
        match ink {
            Some(Ink::Process([cyan, m, y, k])) => {
                if stroke {
                    c.set_stroke_cmyk(cyan, m, y, k);
                } else {
                    c.set_fill_cmyk(cyan, m, y, k);
                }
            }
            Some(Ink::Spot {
                name,
                alternate,
                tint,
            }) => {
                let (reference, original) = *self
                    .registry
                    .spots
                    .entry(name.to_owned())
                    .or_insert_with(|| {
                        let reference = self.alloc.bump();
                        let mut separation = self
                            .pdf
                            .color_space(reference)
                            .separation(Name(name.as_bytes()));
                        separation.alternate_color_space().device_cmyk();
                        separation
                            .tint_exponential()
                            .domain([0., 1.])
                            .range([0., 1., 0., 1., 0., 1., 0., 1.])
                            .c0([0.; 4])
                            .c1(alternate)
                            .n(1.);
                        (reference, alternate)
                    });
                if original != alternate {
                    return Err(format!("Conflicting alternate colours for ink '{name}'").into());
                }
                let key = format!("Ink{}", reference.get());
                self.spaces.insert(key.clone(), reference);
                if stroke {
                    c.set_stroke_color_space(Name(key.as_bytes()))
                        .set_stroke_color([tint]);
                } else {
                    c.set_fill_color_space(Name(key.as_bytes()))
                        .set_fill_color([tint]);
                }
            }
            None => {
                let usvg::Paint::Color(color) = preview else {
                    return Err("Non-solid paint requires --proof".into());
                };
                let [r, g, b] = [color.red, color.green, color.blue].map(|v| v as f32 / 255.);
                if let Some(transform) = &self.registry.conversion {
                    let mut ink = [0; 4];
                    transform.convert(&[color.red, color.green, color.blue], &mut ink)?;
                    let [c1, m, y, k] = ink.map(|v| v as f32 / 255.);
                    if stroke {
                        c.set_stroke_cmyk(c1, m, y, k);
                    } else {
                        c.set_fill_cmyk(c1, m, y, k);
                    }
                } else if self.registry.rgb.is_some() {
                    if stroke {
                        c.set_stroke_color_space(Name(b"WorkingRGB"))
                            .set_stroke_color([r, g, b]);
                    } else {
                        c.set_fill_color_space(Name(b"WorkingRGB"))
                            .set_fill_color([r, g, b]);
                    }
                } else if r == g && g == b {
                    if stroke {
                        c.set_stroke_cmyk(0., 0., 0., 1. - r);
                    } else {
                        c.set_fill_cmyk(0., 0., 0., 1. - r);
                    }
                } else if stroke {
                    c.set_stroke_rgb(r, g, b);
                } else {
                    c.set_fill_rgb(r, g, b);
                }
            }
        }
        Ok(())
    }

    fn draw(&mut self, p: &usvg::Path, inks: Paints) -> Result<()> {
        if !p.is_visible() {
            return Ok(());
        }
        self.c.save_state();
        if inks.overprint {
            if self.registry.overprint.is_none() {
                let r = self.alloc.bump();
                self.pdf
                    .ext_graphics(r)
                    .overprint(true)
                    .overprint_fill(true)
                    .overprint_mode(OverprintMode::IgnoreZeroChannel);
                self.registry.overprint = Some(r);
            }
            self.c.set_parameters(Name(b"Overprint"));
        }
        if let Some(f) = p.fill() {
            if f.opacity().get() != 1. {
                return Err("Transparent fill requires --proof".into());
            }
            self.paint(inks.fill, f.paint(), false)?;
        }
        if let Some(s) = p.stroke() {
            if s.opacity().get() != 1. {
                return Err("Transparent stroke requires --proof".into());
            }
            self.paint(inks.stroke, s.paint(), true)?;
            self.c
                .set_line_width(s.width().get())
                .set_miter_limit(s.miterlimit().get())
                .set_line_cap(match s.linecap() {
                    usvg::LineCap::Butt => LineCapStyle::ButtCap,
                    usvg::LineCap::Round => LineCapStyle::RoundCap,
                    usvg::LineCap::Square => LineCapStyle::ProjectingSquareCap,
                })
                .set_line_join(match s.linejoin() {
                    usvg::LineJoin::Round => LineJoinStyle::RoundJoin,
                    usvg::LineJoin::Bevel => LineJoinStyle::BevelJoin,
                    _ => LineJoinStyle::MiterJoin,
                });
            if let Some(dashes) = s.dasharray() {
                self.c
                    .set_dash_pattern(dashes.iter().copied(), s.dashoffset());
            }
        }
        path(&mut self.c, p, Transform::identity());
        match (p.fill().map(|f| f.rule()), p.stroke().is_some()) {
            (Some(usvg::FillRule::EvenOdd), true) => self.c.fill_even_odd_and_stroke(),
            (Some(usvg::FillRule::EvenOdd), false) => self.c.fill_even_odd(),
            (Some(_), true) => self.c.fill_nonzero_and_stroke(),
            (Some(_), false) => self.c.fill_nonzero(),
            (None, true) => self.c.stroke(),
            _ => self.c.end_path(),
        };
        self.c.restore_state();
        Ok(())
    }

    fn image(&mut self, img: &usvg::Image) -> Result<()> {
        let bytes = match img.kind() {
            usvg::ImageKind::JPEG(b) | usvg::ImageKind::PNG(b) => b,
            _ => return Err("Unsupported print image".into()),
        };
        let pixels = image::load_from_memory(bytes)?;
        let (w, h) = (pixels.width() as i32, pixels.height() as i32);
        let mut embed = |data: &[u8], gray: bool, mask: Option<Ref>| -> Result<Ref> {
            let mut stream = flate2::write::ZlibEncoder::new(vec![], flate2::Compression::fast());
            stream.write_all(data)?;
            let data = stream.finish()?;
            let r = self.alloc.bump();
            let mut x = self.pdf.image_xobject(r, &data);
            x.filter(Filter::FlateDecode);
            x.width(w).height(h).bits_per_component(8);
            if gray {
                x.color_space().device_gray()
            } else if self.registry.conversion.is_some() {
                x.color_space().device_cmyk()
            } else if let Some(rgb) = self.registry.rgb {
                x.color_space().icc_based(rgb)
            } else {
                x.color_space().device_rgb()
            }
            if let Some(m) = mask {
                x.s_mask(m);
            }
            Ok(r)
        };
        let mask = if pixels.color().has_alpha() {
            let alpha: Vec<_> = pixels.to_rgba8().pixels().map(|p| p[3]).collect();
            Some(embed(&alpha, true, None)?)
        } else {
            None
        };
        let rgb = pixels.into_rgb8();
        let r = if let Some(transform) = &self.registry.conversion {
            let mut cmyk = vec![0; rgb.len() / 3 * 4];
            transform.convert(&rgb, &mut cmyk)?;
            embed(&cmyk, false, mask)?
        } else {
            embed(&rgb, false, mask)?
        };
        let key = format!("Image{}", r.get());
        self.c
            .save_state()
            .transform([w as f32, 0., 0., -(h as f32), 0., h as f32])
            .x_object(Name(key.as_bytes()))
            .restore_state();
        self.images.push((key, r));
        Ok(())
    }

    fn group(&mut self, g: &usvg::Group, inherited: Paints<'_>) -> Result<()> {
        if g.opacity().get() != 1.
            || g.mask().is_some()
            || !g.filters().is_empty()
            || g.blend_mode() != usvg::BlendMode::Normal
        {
            return Err("Transparency or effects on ink pages require --proof".into());
        }
        self.c.save_state().transform(matrix(g.transform()));
        if let Some(clip) = g.clip_path() {
            for node in clip.root().children() {
                let usvg::Node::Path(p) = node else {
                    return Err("Unsupported clip geometry".into());
                };
                path(&mut self.c, p, clip.transform());
            }
            self.c.clip_nonzero().end_path();
        }
        for node in g.children() {
            let ink = if let Some(p) = self.plan.paints.get(node.id()) {
                self.used.insert(node.id().to_owned());
                *p
            } else {
                inherited
            };
            match node {
                usvg::Node::Group(child) => self.group(child, ink)?,
                usvg::Node::Text(text) => self.group(text.flattened(), ink)?,
                usvg::Node::Path(p) => self.draw(p, ink)?,
                usvg::Node::Image(img) => self.image(img)?,
            }
        }
        self.c.restore_state();
        Ok(())
    }
}

pub(super) fn form(
    pdf: &mut Pdf,
    alloc: &mut Ref,
    registry: &mut Registry,
    tree: &usvg::Tree,
    plan: &Plan,
) -> Result<Ref> {
    let mut writer = Writer {
        pdf,
        alloc,
        registry,
        plan,
        spaces: BTreeMap::new(),
        images: vec![],
        used: HashSet::new(),
        c: Content::new(),
    };
    writer.c.transform([
        1. / tree.size().width(),
        0.,
        0.,
        -1. / tree.size().height(),
        0.,
        1.,
    ]);
    writer.group(tree.root(), Paints::default())?;
    for id in plan.paints.keys() {
        if !writer.used.contains(*id) {
            return Err(format!("Could not resolve print geometry for '{id}'").into());
        }
    }
    let r = writer.alloc.bump();
    let data = writer.c.finish();
    let mut form = writer.pdf.form_xobject(r, &data);
    form.bbox(Rect::new(0., 0., 1., 1.));
    let mut resources = form.resources();
    if !writer.spaces.is_empty() || writer.registry.rgb.is_some() {
        let mut colors = resources.color_spaces();
        if let Some(rgb) = writer.registry.rgb {
            colors
                .insert(Name(b"WorkingRGB"))
                .start::<pdf_writer::writers::ColorSpace>()
                .icc_based(rgb);
        }
        for (key, reference) in writer.spaces {
            colors.pair(Name(key.as_bytes()), reference);
        }
    }
    if !writer.images.is_empty() {
        let mut images = resources.x_objects();
        for (key, reference) in writer.images {
            images.pair(Name(key.as_bytes()), reference);
        }
    }
    if let Some(op) = writer.registry.overprint {
        resources.ext_g_states().pair(Name(b"Overprint"), op);
    }
    Ok(r)
}
