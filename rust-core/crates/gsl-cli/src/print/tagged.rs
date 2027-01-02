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
    rtl: bool,
    vertical: bool,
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
        if (self.mcid.is_some() || self.role == "P")
            && self.spans.is_none()
            && self.role != "Figure"
        {
            e.insert(Name(b"A"))
                .dict()
                .pair(Name(b"O"), Name(b"Layout"))
                .pair(
                    Name(b"WritingMode"),
                    if self.vertical {
                        Name(b"TbRl")
                    } else if self.rtl {
                        Name(b"RlTb")
                    } else {
                        Name(b"LrTb")
                    },
                );
        }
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
    inline: Option<&'a Value>,
    table: Option<(&'a str, Option<u64>)>,
    anchor: Option<[f32; 2]>,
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
                if let Some([x, y]) = &mut paint.anchor {
                    *x += pt(v["geometry"]["x_mm"].as_f64().unwrap_or_default());
                    *y += pt(v["geometry"]["y_mm"].as_f64().unwrap_or_default());
                }
                if v["inline_direction"].is_string() {
                    paint.inline = Some(v);
                }
                if paint.data["cell"].is_array() && paint.table.is_none() {
                    paint.table = v["id"].as_str().map(|id| (id, v["reading_order"].as_u64()));
                }
            }
            parents.pop();
        } else {
            let mut node = n.clone();
            selectable(&mut node);
            let outlined = v["reading_text"].is_string()
                || (node.kind == "text" && !node.props.iter().any(|p| p.key == "@selectable"));
            let anchor = outlined.then(|| {
                [
                    pt(v["geometry"]["x_mm"].as_f64().unwrap_or_default()),
                    pt(v["geometry"]["y_mm"].as_f64().unwrap_or_default()),
                ]
            });
            for ancestor in parents.iter().rev() {
                node = NodeAst {
                    children: vec![node],
                    ..ancestor.clone()
                };
            }
            out.push(Paint {
                anchor,
                node,
                layer,
                data: v,
                inline: None,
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
                "font-features"
                    | "font-variations"
                    | "font-optical-sizing"
                    | "letter-spacing"
                    | "direction"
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
    paragraph: Option<(String, usize)>,
    ruby: Option<(String, usize, usize)>,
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
            if e.language
                .as_deref()
                .and_then(|s| s.split('-').next())
                .is_some_and(|s| s.eq_ignore_ascii_case("und"))
            {
                return Err(
                    format!("Undetermined text language on page {page} in {}", e.source).into(),
                );
            }
            if e.language
                .as_deref()
                .is_some_and(|lang| !valid_language(lang))
            {
                return Err(format!("Invalid text language on page {page} in {}", e.source).into());
            }
            if e.role == "P" && !e.children.is_empty() {
                // Ruby nests span text two levels below the paragraph.
                let mut text = String::new();
                let mut stack: Vec<_> = e.children.iter().rev().collect();
                while let Some(id) = stack.pop() {
                    let node = by_id[id];
                    if let Some(value) = &node.text {
                        text.push_str(value);
                    } else {
                        stack.extend(node.children.iter().rev());
                    }
                }
                if !balanced(&text) {
                    return Err(
                        format!("Unbalanced bidi controls on page {page} in {}", e.source).into(),
                    );
                }
                if !readable(&text) {
                    return Err(
                        format!("Empty inline paragraph on page {page} in {}", e.source).into(),
                    );
                }
            }
            if e.role != "Span" && e.text.as_deref().is_some_and(|text| !balanced(text)) {
                return Err(
                    format!("Unbalanced bidi controls on page {page} in {}", e.source).into(),
                );
            }
            if matches!(e.role.as_str(), "Link" | "TH") && !e.text.as_deref().is_some_and(readable)
            {
                return Err(
                    format!("Empty {} label on page {page} in {}", e.role, e.source).into(),
                );
            }
        }
        let mut last = None;
        let mut previous_source = None;
        for id in &section.children {
            let e = by_id[id];
            if e.rank.is_some() && e.rank == last && previous_source != Some(&e.source) {
                return Err(
                    format!("Duplicate reading-order on page {page} in {}", e.source).into(),
                );
            }
            previous_source = Some(&e.source);
            last = e.rank;
            if let Some(level) = e.role.strip_prefix('H').and_then(|s| s.parse::<u8>().ok()) {
                if level > *heading + 1 || !e.text.as_deref().is_some_and(readable) {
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
            rtl: false,
            vertical: false,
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
        let role = if let Some(group) = paint.inline {
            let id = group["id"].as_str().ok_or("Missing inline frame ID")?;
            let base = v["paragraph_direction"].as_str();
            if base.is_some() || self.paragraph.as_ref().is_none_or(|(name, _)| name != id) {
                let idx = self.child(alloc, 0, "P");
                let item = &mut self.elements[idx];
                item.rank = group["reading_order"].as_u64();
                item.source = id.into();
                self.ruby = None;
                item.vertical = group["writing_mode"] == "vertical-rl";
                item.rtl = base.map_or(group["inline_direction"] == "rtl", |d| d == "rtl");
                item.language = group["language"].as_str().map(str::to_owned);
                self.paragraph = Some((id.into(), idx));
            }
            parent = self.paragraph.as_ref().unwrap().1;
            // Without a frame language, promote a common span language.
            // As soon as spans disagree, leave language on the spans alone.
            if group["language"].is_null() {
                let paragraph = &mut self.elements[parent];
                let language = v["language"].as_str();
                if paragraph.children.is_empty() {
                    paragraph.language = language.map(str::to_owned);
                } else if !paragraph
                    .language
                    .as_deref()
                    .zip(language)
                    .is_some_and(|(a, b)| a.eq_ignore_ascii_case(b))
                {
                    paragraph.language = None;
                }
            }
            if let Some(id) = v["ruby_id"].as_str() {
                let role = match v["ruby_role"].as_str() {
                    Some(role @ ("RB" | "RT")) => role,
                    _ => return Err("Invalid ruby role".into()),
                };
                let (ruby, part) = match &self.ruby {
                    Some((key, ruby, part)) if key == id => {
                        let (ruby, part) = (*ruby, *part);
                        if self.elements[part].role == role {
                            (ruby, part)
                        } else {
                            (ruby, self.child(alloc, ruby, role))
                        }
                    }
                    _ => {
                        let ruby = self.child(alloc, parent, "Ruby");
                        (ruby, self.child(alloc, ruby, role))
                    }
                };
                self.ruby = Some((id.into(), ruby, part));
                parent = part;
            } else {
                self.ruby = None;
            }
            "Span".into()
        } else if let Some((table, rank)) = paint.table {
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
        let direction = t["direction"]
            .as_str()
            .or_else(|| v["children"][0]["text"]["direction"].as_str())
            .unwrap_or("auto");
        elem.vertical = paint.inline.is_some_and(|g| {
            g["writing_mode"] == "vertical-rl"
                && v["rotate_deg"].as_f64().map(f64::abs) != Some(90.)
        });
        elem.rtl = gsl_syntax::is_rtl(direction, text.unwrap_or_default());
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
        // Poppler recognizes inline ActualText on Span. The structure tree
        // still carries the semantic role and references this same MCID.
        let tag = if text.is_some() { "Span" } else { &role };
        let mut bdc = content.begin_marked_content_with_properties(Name(tag.as_bytes()));
        let mut props = bdc.properties();
        props.identify(mcid);
        if let Some(s) = text {
            props.actual_text(TextStr(s));
        }
        Ok(())
    }
}

// Poppler needs a text-showing operator to locate ActualText on outlined
// artwork. Embed a single space with no ink and scale it to the frame.
fn anchor_font(pdf: &mut Pdf, alloc: &mut Ref) -> Ref {
    let id = alloc.bump();
    let space = alloc.bump();
    pdf.stream(space, b"1000 0 d0");
    let mut font = pdf.type3_font(id);
    font.bbox(Rect::new(0., 0., 1000., 1000.))
        .matrix([0.001, 0., 0., 0.001, 0., 0.])
        .encoding_predefined(Name(b"WinAnsiEncoding"))
        .first_char(32)
        .last_char(32)
        .widths([1000.]);
    font.char_procs().pair(Name(b"space"), space);
    font.resources();
    id
}

fn rtl_language(lang: &str) -> bool {
    let lower = lang.to_ascii_lowercase();
    let mut parts = lower.split('-');
    let main = parts.next().unwrap_or_default();
    match parts.find(|s| s.len() == 4 && s.bytes().all(|b| b.is_ascii_alphabetic())) {
        Some(script) => matches!(
            script,
            "arab" | "hebr" | "thaa" | "syrc" | "nkoo" | "adlm" | "rohg"
        ),
        None => matches!(
            main,
            "ar" | "he" | "fa" | "ur" | "ps" | "yi" | "dv" | "sd" | "ug" | "ckb"
        ),
    }
}

fn valid_language(lang: &str) -> bool {
    let mut parts = lang.split('-');
    let primary = parts.next().unwrap_or_default();
    (2..=8).contains(&primary.len())
        && primary.bytes().all(|b| b.is_ascii_alphabetic())
        && !primary.eq_ignore_ascii_case("und")
        && parts
            .all(|p| !p.is_empty() && p.len() <= 8 && p.bytes().all(|b| b.is_ascii_alphanumeric()))
}

fn readable(text: &str) -> bool {
    use icu_properties::{
        props::{DefaultIgnorableCodePoint, GeneralCategory},
        CodePointMapData, CodePointSetData,
    };
    let invisible = CodePointSetData::new::<DefaultIgnorableCodePoint>();
    let category = CodePointMapData::<GeneralCategory>::new();
    text.chars().any(|c| {
        !c.is_whitespace()
            && !c.is_control()
            && c != '\u{2800}'
            && !invisible.contains(c)
            && category.get(c) != GeneralCategory::Format
    })
}

fn balanced(text: &str) -> bool {
    let mut stack = Vec::new();
    for c in text.chars() {
        match c {
            '\u{202a}' | '\u{202b}' | '\u{202d}' | '\u{202e}' => stack.push('\u{202c}'),
            '\u{2066}'..='\u{2068}' => stack.push('\u{2069}'),
            '\u{202c}' | '\u{2069}' if stack.pop() != Some(c) => return false,
            '\r' | '\n' | '\u{85}' | '\u{2029}' if !stack.is_empty() => return false,
            _ => (),
        }
    }
    stack.is_empty()
}

pub(super) fn render(job: &Job, lang: &str, title: &str, ua: bool) -> Result<Vec<u8>> {
    if ua && !balanced(title) {
        return Err("Unbalanced bidi controls in document title".into());
    }
    if !valid_language(lang) || !readable(title) || title.chars().any(char::is_control) {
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
        let rtl = rtl_language(lang);
        use pdf_writer::types::Direction;
        cat.viewer_preferences()
            .display_doc_title(true)
            .direction(if rtl { Direction::R2L } else { Direction::L2R });
        if let Some(root) = outline {
            cat.outlines(root);
        }
        if job.doc.props.iter().any(|p| p.key == "binding-offset") {
            cat.page_layout(if rtl {
                pdf_writer::types::PageLayout::TwoPageLeft
            } else {
                pdf_writer::types::PageLayout::TwoPageRight
            });
        }
    }
    let mut options = usvg::Options::default();
    options.image_href_resolver.resolve_string = Box::new(|_, _| None);
    options.fontdb_mut().load_system_fonts();
    let mut fonts = None;
    let mut previous_heading = 0;
    let mut meaningful = false;
    let mut anchor = None;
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
                rtl: false,
                vertical: false,
                source: String::new(),
                children: vec![],
                mcid: None,
                text: None,
                spans: None,
                links: vec![],
            }],
            parents: vec![],
            annotations: links.clone().into_iter(),
            paragraph: None,
            ruby: None,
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
            if ua {
                if let Some(description) = paint.data["text"]["link_description"].as_str() {
                    if !readable(description) {
                        return Err(
                            format!("Empty link description in {}", paint.data["id"]).into()
                        );
                    }
                    if !balanced(description) {
                        return Err(format!(
                            "Unbalanced bidi controls in link description in {}",
                            paint.data["id"]
                        )
                        .into());
                    }
                }
                if paint.data["alt"]
                    .as_str()
                    .is_some_and(|alt| !alt.is_empty() && !readable(alt))
                {
                    return Err(format!(
                        "Empty figure description on page {} in {}",
                        i + 1,
                        paint.data["id"]
                    )
                    .into());
                }
                if paint.inline.is_some() {
                    let reading = paint.data["reading_text"]
                        .as_str()
                        .unwrap_or_default()
                        .trim();
                    let mut display = paint.data["text"]["content"].as_str().map(str::trim);
                    if paint.data["discretionary_hyphen"] == true {
                        display = display.and_then(|s| s.strip_suffix('-'));
                    }
                    if reading.is_empty() || display != Some(reading) {
                        return Err(format!(
                            "Inline replacement text differs from content on page {} in {}",
                            i + 1,
                            paint.data["id"]
                        )
                        .into());
                    }
                }
            }
            if ua && missing_glyphs(paint.data) {
                return Err(
                    format!("Missing glyphs on page {} in {}", i + 1, paint.data["id"]).into(),
                );
            }
            tags.begin(&mut alloc, &mut stream, &paint, &mut objects)?;
            let v = paint.data;
            let text = &v["text"];
            if let Some([left, top]) = paint.anchor.filter(|_| {
                v["reading_text"]
                    .as_str()
                    .or_else(|| text["content"].as_str())
                    .is_some_and(|s| !s.is_empty())
            }) {
                anchor.get_or_insert_with(|| anchor_font(&mut pdf, &mut alloc));
                let g = &v["geometry"];
                let size = text["font_size_pt"]
                    .as_f64()
                    .or_else(|| v["children"][0]["text"]["font_size_pt"].as_f64())
                    .unwrap_or(12.) as f32;
                let x = inset + left;
                let y = h - inset - top - size * 0.85;
                let width = pt(g["w_mm"].as_f64().unwrap_or_default());
                // Keep the invisible text position aligned with the outlined
                // word when a vertical story rotates it about the box center.
                let rotation = v["rotate_deg"].as_f64().unwrap_or_default();
                let matrix = if paint.inline.is_some() && rotation.abs() == 90. {
                    let sign = rotation.signum() as f32;
                    [
                        0.,
                        -sign * width,
                        sign * size,
                        0.,
                        x + width * 0.5 - sign * size * 0.35,
                        h - inset - top + (sign * width - size) * 0.5,
                    ]
                } else {
                    [width.max(size), 0., 0., size, x, y]
                };
                stream
                    .save_state()
                    .begin_text()
                    .set_font(Name(b"GSLAnchor"), 1.)
                    .set_text_rendering_mode(pdf_writer::types::TextRenderingMode::Invisible)
                    .set_text_matrix(matrix)
                    .show(pdf_writer::Str(b" "))
                    .end_text()
                    .restore_state();
            }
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
            meaningful |= e.text.as_deref().is_some_and(readable);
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
        if let Some(font) = anchor {
            resources.fonts().pair(Name(b"GSLAnchor"), font);
        }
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
