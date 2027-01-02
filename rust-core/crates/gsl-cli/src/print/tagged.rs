//! Native reader PDFs. Each semantic object owns a marked invocation of its
//! artwork form. The ParentTree maps both content IDs and annotation keys back.
use super::*;
use gsl_syntax::{LayerAst, NodeAst, PageAst, Prop};
use pdf_writer::TextStr;

pub(super) fn validate(checker: &str, path: &Path) -> Result<()> {
    let result = std::process::Command::new(checker)
        .args(["-f", "ua1", "--format", "text"])
        .arg(path)
        .output()
        .map_err(|e| format!("Cannot run veraPDF ({checker}): {e}"))?;
    let stdout = String::from_utf8(result.stdout)?;
    let mut lines = stdout.lines();
    if !result.status.success()
        || !lines
            .next()
            .is_some_and(|s| s.starts_with("PASS ") && s.ends_with(" ua1"))
        || lines.next().is_some()
    {
        return Err(format!(
            "PDF/UA-1 validation failed: {stdout} {}",
            String::from_utf8_lossy(&result.stderr)
        )
        .into());
    }
    eprintln!(
        "veraPDF passed PDF/UA-1 machine checks. Review reading order and descriptions manually."
    );
    Ok(())
}

fn xml(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
}

fn metadata(title: &str, lang: &str, ua: bool) -> String {
    let id = if ua {
        "<pdfuaid:part>1</pdfuaid:part>"
    } else {
        ""
    };
    format!(
        r#"<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:pdfuaid="http://www.aiim.org/pdfua/ns/id/">
<dc:title><rdf:Alt><rdf:li xml:lang="x-default">{}</rdf:li></rdf:Alt></dc:title>
<dc:language><rdf:Bag><rdf:li>{lang}</rdf:li></rdf:Bag></dc:language>{id}
</rdf:Description></rdf:RDF></x:xmpmeta>
<?xpacket end="w"?>"#,
        xml(title)
    )
}

struct Element {
    id: Ref,
    parent: Ref,
    role: String,
    children: Vec<Ref>,
    language: Option<String>,
    rank: Option<u64>,
    source: String,
    mcid: Option<i32>,
    text: Option<String>,
    spans: Option<(i32, i32)>,
    links: Vec<Ref>,
}
impl Element {
    fn write(self, pdf: &mut Pdf, page: Ref) {
        let mut e = pdf.indirect(self.id).dict();
        e.pair(Name(b"Type"), Name(b"StructElem"))
            .pair(Name(b"P"), self.parent)
            .pair(Name(b"S"), Name(self.role.as_bytes()))
            .pair(Name(b"Pg"), page);
        if let Some(lang) = self.language {
            e.pair(Name(b"Lang"), TextStr(&lang));
        }
        if let Some(text) = self.text {
            let key = if self.role == "Figure" {
                Name(b"Alt")
            } else {
                Name(b"ActualText")
            };
            e.pair(key, TextStr(&text));
        }
        if let Some((rs, cs)) = self.spans {
            let mut table = e.insert(Name(b"A")).dict();
            table
                .pair(Name(b"O"), Name(b"Table"))
                .pair(Name(b"RowSpan"), rs)
                .pair(Name(b"ColSpan"), cs);
            if self.role == "TH" {
                table.pair(Name(b"Scope"), Name(b"Column"));
            }
        }
        let mut kids = e.insert(Name(b"K")).array();
        kids.items(self.children);
        if let Some(i) = self.mcid {
            kids.item(i);
        }
        for link in self.links {
            kids.push()
                .dict()
                .pair(Name(b"Type"), Name(b"OBJR"))
                .pair(Name(b"Obj"), link)
                .pair(Name(b"Pg"), page);
        }
    }
}

struct Paint<'a> {
    node: NodeAst,
    layer: usize,
    data: &'a Value,
    table: Option<(&'a str, Option<u64>)>,
}

fn visible(n: &Value) -> bool {
    n["visible"] != false && n["opacity"].as_f64() != Some(0.)
}

fn missing_glyphs(node: &Value) -> bool {
    node["text"]["missing_glyphs"].as_u64().unwrap_or_default() > 0
        || node["children"]
            .as_array()
            .is_some_and(|children| children.iter().any(missing_glyphs))
}

fn collect<'a>(
    nodes: &[NodeAst],
    data: &'a Value,
    layer: usize,
    parents: &mut Vec<NodeAst>,
    out: &mut Vec<Paint<'a>>,
) -> Result<()> {
    let items = data.as_array().ok_or("Missing GIR artwork")?;
    if nodes.len() != items.len() {
        return Err("GIR artwork mismatch".into());
    }
    for (n, v) in nodes.iter().zip(items) {
        if !visible(v) {
            continue;
        }
        if n.kind == "group" && v["reading_text"].is_null() {
            if v["opacity"].as_f64().unwrap_or(1.) != 1.
                || v["blend"].as_str().unwrap_or("normal") != "normal"
            {
                return Err("Flatten group opacity and blending before tagged export".into());
            }
            parents.push(NodeAst {
                id: n.id.clone(),
                kind: n.kind.clone(),
                props: n.props.clone(),
                children: vec![],
            });
            let start = out.len();
            collect(&n.children, &v["children"], layer, parents, out)?;
            for paint in &mut out[start..] {
                if paint.data["cell"].is_array() && paint.table.is_none() {
                    paint.table = v["id"].as_str().map(|id| (id, v["reading_order"].as_u64()));
                }
            }
            parents.pop();
        } else {
            let mut node = n.clone();
            selectable(&mut node);
            for ancestor in parents.iter().rev() {
                node = NodeAst {
                    children: vec![node],
                    ..ancestor.clone()
                };
            }
            out.push(Paint {
                node,
                layer,
                data: v,
                table: None,
            });
        }
    }
    Ok(())
}

fn selectable(node: &mut NodeAst) {
    if node.kind == "text"
        && !node.props.iter().any(|p| {
            matches!(
                p.key.as_str(),
                "font-features" | "letter-spacing" | "direction"
            )
        })
    {
        node.props.push(Prop {
            key: "@selectable".into(),
            value: "true".into(),
        });
    }
    for child in &mut node.children {
        selectable(child);
    }
}

struct Tags {
    elements: Vec<Element>,
    parents: Vec<Ref>,
    annotations: std::vec::IntoIter<Ref>,
    table: Option<(String, usize, i64, usize)>,
}

impl Tags {
    // Change only the section's child references. MCIDs, ParentTree entries,
    // link annotations and the order of painted forms must stay in sync.
    fn order(&mut self, strict: bool, page: usize, heading: &mut u8) -> Result<()> {
        let (section, others) = self.elements.split_first_mut().ok_or("Missing section")?;
        let by_id: HashMap<_, _> = others.iter().map(|e| (e.id, e)).collect();
        section
            .children
            .sort_by_key(|id| by_id[id].rank.unwrap_or(u64::MAX));
        if !strict {
            return Ok(());
        }
        for e in others.iter() {
            if matches!(e.role.as_str(), "Link" | "TH")
                && e.text.as_deref().unwrap_or_default().trim().is_empty()
            {
                return Err(
                    format!("Empty {} label on page {page} in {}", e.role, e.source).into(),
                );
            }
        }
        let mut last = None;
        for id in &section.children {
            let e = by_id[id];
            if e.rank.is_some() && e.rank == last {
                return Err(
                    format!("Duplicate reading-order on page {page} in {}", e.source).into(),
                );
            }
            last = e.rank;
            if let Some(level) = e.role.strip_prefix('H').and_then(|s| s.parse::<u8>().ok()) {
                if level > *heading + 1 || e.text.as_deref().unwrap_or_default().trim().is_empty() {
                    return Err(format!(
                        "Empty or skipped H{level} in reading order on page {page} in {}",
                        e.source
                    )
                    .into());
                }
                *heading = level;
            }
        }
        Ok(())
    }

    fn child(&mut self, alloc: &mut Ref, parent: usize, role: &str) -> usize {
        let id = alloc.bump();
        self.elements[parent].children.push(id);
        let index = self.elements.len();
        self.elements.push(Element {
            id,
            parent: self.elements[parent].id,
            role: role.into(),
            rank: None,
            language: None,
            source: String::new(),
            children: vec![],
            mcid: None,
            text: None,
            spans: None,
            links: vec![],
        });
        index
    }

    fn begin(
        &mut self,
        alloc: &mut Ref,
        content: &mut Content,
        paint: &Paint,
        objects: &mut Vec<Ref>,
    ) -> Result<()> {
        let v = paint.data;
        if v["kind"] == "table" {
            return Err("Recompile this legacy table from GSL source for tagged export".into());
        }
        let t = &v["text"];
        let text = v["reading_text"].as_str().or_else(|| t["content"].as_str());
        let alt = v["alt"].as_str();
        let link_count = t["line_links"].as_array().map_or_else(
            || usize::from(!t["href"].is_null() || !t["link_page"].is_null()),
            Vec::len,
        );
        let mut parent = 0;
        let mut spans = None;
        let role = if let Some((table, rank)) = paint.table {
            let cell = &v["cell"];
            let row = cell[0].as_i64().ok_or("Missing row")?;
            if self.table.as_ref().is_none_or(|(name, ..)| name != table) {
                let idx = self.child(alloc, 0, "Table");
                self.elements[idx].rank = rank;
                self.elements[idx].source = table.into();
                self.table = Some((table.into(), idx, 0, 0));
            }
            let (_, tab, prev, tr) = *self.table.as_ref().unwrap();
            parent = if prev != row {
                let idx = self.child(alloc, tab, "TR");
                self.table = Some((table.into(), tab, row, idx));
                idx
            } else {
                tr
            };
            spans = Some((
                cell[2].as_i64().ok_or("Missing row span")?.try_into()?,
                cell[3].as_i64().ok_or("Missing column span")?.try_into()?,
            ));
            if row == 1 { "TH" } else { "TD" }.to_owned()
        } else if link_count > 0 {
            "Link".into()
        } else if let Some(level) = t["bookmark_level"].as_u64() {
            format!("H{level}")
        } else if text.is_some() {
            "P".into()
        } else if alt.is_some_and(|s| !s.trim().is_empty()) {
            "Figure".into()
        } else {
            if alt.is_none() && matches!(v["kind"].as_str(), Some("image" | "qrcode" | "barcode")) {
                return Err(
                    format!("Supply alt text or an explicit empty alt on {}", v["id"]).into(),
                );
            }
            content.begin_marked_content(Name(b"Artifact"));
            return Ok(());
        };
        let idx = self.child(alloc, parent, &role);
        let elem = &mut self.elements[idx];
        let mcid = self.parents.len() as i32;
        elem.language = v["language"].as_str().map(str::to_owned);
        elem.rank = v["reading_order"].as_u64();
        elem.source = v["id"].as_str().unwrap_or_default().into();
        elem.mcid = Some(mcid);
        elem.spans = spans;
        elem.text = text.or(alt).map(str::to_owned);
        self.parents.push(elem.id);
        for _ in 0..link_count {
            elem.links
                .push(self.annotations.next().ok_or("Missing annotation")?);
            objects.push(elem.id);
        }
        let mut bdc = content.begin_marked_content_with_properties(Name(role.as_bytes()));
        let mut props = bdc.properties();
        props.identify(mcid);
        if let Some(s) = text {
            props.actual_text(TextStr(s));
        }
        Ok(())
    }
}

pub(super) fn render(job: &Job, lang: &str, title: &str, ua: bool) -> Result<Vec<u8>> {
    let mut parts = lang.split('-');
    let primary = parts.next().unwrap_or_default();
    if !(2..=8).contains(&primary.len())
        || !primary.bytes().all(|b| b.is_ascii_alphabetic())
        || primary.eq_ignore_ascii_case("und")
        || parts
            .any(|p| p.is_empty() || p.len() > 8 || !p.bytes().all(|b| b.is_ascii_alphanumeric()))
        || title.trim().is_empty()
        || title.chars().any(char::is_control)
    {
        return Err("Expected a language tag and nonempty title".into());
    }
    let mut pdf = Pdf::new();
    pdf.set_version(1, 7);
    let mut alloc = Ref::new(1);
    let catalog = alloc.bump();
    let pages = alloc.bump();
    let tree = alloc.bump();
    let doc = alloc.bump();
    let meta = alloc.bump();
    let refs: Vec<_> = job.doc.pages.iter().map(|_| Some(alloc.bump())).collect();
    let data = &job.gir["document"]["pages"];
    let outline = navigation::outline(&mut pdf, &mut alloc, data, &refs);
    pdf.metadata(meta, metadata(title, lang, ua).as_bytes());
    pdf.document_info(alloc.bump()).title(TextStr(title));
    {
        let mut cat = pdf.catalog(catalog);
        cat.pages(pages).metadata(meta).lang(TextStr(lang));
        cat.pair(Name(b"StructTreeRoot"), tree);
        cat.mark_info().marked(true);
        cat.viewer_preferences().display_doc_title(true);
        if let Some(root) = outline {
            cat.outlines(root);
        }
        if job.doc.props.iter().any(|p| p.key == "binding-offset") {
            cat.page_layout(pdf_writer::types::PageLayout::TwoPageRight);
        }
    }
    let mut options = usvg::Options::default();
    options.image_href_resolver.resolve_string = Box::new(|_, _| None);
    options.fontdb_mut().load_system_fonts();
    let mut fonts = None;
    let mut previous_heading = 0;
    let mut meaningful = false;
    let mut sections = vec![];
    let mut parents = vec![];
    let mut objects = vec![];
    for (i, source) in job.doc.pages.iter().enumerate() {
        let pg = refs[i].unwrap();
        let p = &data[i];
        let bleed = if job.bleed {
            p["bleed_mm"].as_f64().unwrap_or_default()
        } else {
            0.
        };
        let inset = pt(bleed);
        let w = pt(p["trim_box"]["w_mm"].as_f64().ok_or("Missing width")? + 2. * bleed);
        let h = pt(p["trim_box"]["h_mm"].as_f64().ok_or("Missing height")? + 2. * bleed);
        if w <= 2. * inset || h <= 2. * inset || w > 14400. || h > 14400. {
            return Err("Invalid PDF dimensions".into());
        }
        let links = navigation::links(
            &mut pdf,
            &mut alloc,
            p,
            &refs,
            inset,
            h,
            Some((pg, (refs.len() + objects.len()) as i32)),
        )?;
        let section = alloc.bump();
        sections.push(section);
        let mut tags = Tags {
            elements: vec![Element {
                id: section,
                parent: doc,
                role: "Sect".into(),
                rank: None,
                language: None,
                source: String::new(),
                children: vec![],
                mcid: None,
                text: None,
                spans: None,
                links: vec![],
            }],
            parents: vec![],
            annotations: links.clone().into_iter(),
            table: None,
        };
        let mut paints = vec![];
        for (j, layer) in source.layers.iter().enumerate() {
            let v = &p["layers"][j];
            if !visible(v) || layer.is_plate {
                continue;
            }
            if v["opacity"].as_f64().unwrap_or(1.) != 1.
                || v["blend"].as_str().unwrap_or("normal") != "normal"
            {
                return Err("Flatten layer opacity and blending before tagged export".into());
            }
            collect(&layer.nodes, &v["nodes"], j, &mut vec![], &mut paints)?;
        }
        let mut forms = vec![];
        let mut stream = Content::new();
        for (k, paint) in paints.into_iter().enumerate() {
            if ua && missing_glyphs(paint.data) {
                return Err(
                    format!("Missing glyphs on page {} in {}", i + 1, paint.data["id"]).into(),
                );
            }
            tags.begin(&mut alloc, &mut stream, &paint, &mut objects)?;
            let layer = &source.layers[paint.layer];
            let single = DocumentAst {
                gsl_version: job.doc.gsl_version.clone(),
                id: job.doc.id.clone(),
                props: job.doc.props.clone(),
                outputs: vec![],
                plates: vec![],
                pages: vec![PageAst {
                    id: source.id.clone(),
                    props: source.props.clone(),
                    layers: vec![LayerAst {
                        id: layer.id.clone(),
                        implicit: layer.implicit,
                        is_plate: false,
                        props: layer.props.clone(),
                        nodes: vec![paint.node],
                    }],
                }],
            };
            let (svg, _) =
                gsl_gir::document_to_svg_with_fonts(&single, None, job.root, bleed, &mut fonts)?;
            let tree = usvg::Tree::from_str(&svg, &options)?;
            let (chunk, form) = svg2pdf::to_chunk(&tree, svg2pdf::ConversionOptions::default())
                .map_err(|e| format!("Tagged artwork: {e:?}"))?;
            let mut ids = HashMap::new();
            pdf.extend(&chunk.renumber(|old| *ids.entry(old).or_insert_with(|| alloc.bump())));
            let name = format!("Art{k}");
            stream
                .save_state()
                .transform([w, 0., 0., h, 0., 0.])
                .x_object(Name(name.as_bytes()))
                .restore_state()
                .end_marked_content();
            forms.push((name, ids[&form]));
        }
        if tags.annotations.next().is_some() {
            return Err("Unmatched link annotation".into());
        }
        tags.order(ua, i + 1, &mut previous_heading)?;
        for e in tags.elements {
            meaningful |= e.text.as_ref().is_some_and(|s| !s.trim().is_empty());
            e.write(&mut pdf, pg);
        }
        parents.push(tags.parents);
        let content = alloc.bump();
        pdf.stream(content, &stream.finish());
        let mut page = pdf.page(pg);
        page.parent(pages)
            .contents(content)
            .media_box(Rect::new(0., 0., w, h))
            .trim_box(Rect::new(inset, inset, w - inset, h - inset))
            .struct_parents(i as i32);
        page.pair(Name(b"Tabs"), Name(b"S"));
        if !links.is_empty() {
            page.annotations(links);
        }
        let mut resources = page.resources();
        let mut xs = resources.x_objects();
        for (name, id) in forms {
            xs.pair(Name(name.as_bytes()), id);
        }
    }
    if ua && !meaningful {
        return Err("Document has no readable text or described figures".into());
    }
    pdf.pages(pages)
        .count(refs.len() as i32)
        .kids(refs.iter().flatten().copied());
    {
        let mut root = pdf.indirect(tree).dict();
        root.pair(Name(b"Type"), Name(b"StructTreeRoot"))
            .pair(Name(b"K"), doc)
            .pair(
                Name(b"ParentTreeNextKey"),
                (refs.len() + objects.len()) as i32,
            );
        let mut parent_tree = root.insert(Name(b"ParentTree")).dict();
        let mut nums = parent_tree.insert(Name(b"Nums")).array();
        for (i, items) in parents.into_iter().enumerate() {
            nums.item(i as i32).push().array().items(items);
        }
        for (i, id) in objects.into_iter().enumerate() {
            nums.item((refs.len() + i) as i32).item(id);
        }
    }
    pdf.indirect(doc)
        .dict()
        .pair(Name(b"Type"), Name(b"StructElem"))
        .pair(Name(b"S"), Name(b"Document"))
        .pair(Name(b"P"), tree)
        .insert(Name(b"K"))
        .array()
        .items(sections);
    Ok(pdf.finish())
}
