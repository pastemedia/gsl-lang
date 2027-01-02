//! Loopback-only editor. Project files are read once and changes stay in the browser.
mod assets;
mod edits;
mod outline;
mod pages;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{Read, Write},
    path::Path,
};
use tiny_http::{Header, Method, Request, Response, Server};

const LIMIT: usize = 5 * 1024 * 1024;
const HTML: &str = include_str!("../../../../gsl/resources/index.html");
const POSTER: &str = include_str!("../../../../examples/adaptive/poster.gsl");
const MOTION: &str = include_str!("../../../../examples/adaptive/motion.gsl");
const JOURNAL: &str = include_str!("../../../../examples/adaptive/journal.gsl");

fn preview_options(payload: &Value) -> Result<(Option<&str>, f64), String> {
    let time = payload
        .get("time")
        .map_or(Some(0.), Value::as_f64)
        .ok_or("Expected numeric time")?;
    let variant = payload
        .get("variant")
        .map_or(Some(""), Value::as_str)
        .ok_or("Expected variant name")?;
    let variant = (!variant.is_empty()).then_some(variant);
    Ok((variant, time))
}

fn compile(payload: &Value, patch: bool, root: Option<&Path>) -> Result<Value, String> {
    let source = payload["source"].as_str().ok_or("Expected GSL source")?;
    let (variant, time) = preview_options(payload)?;
    let master = payload["edit_master"].as_str();
    let mut prefix = String::new();
    let mut master_outline = None;
    if let Some(name) = master {
        let target = payload["page_id"].as_str().ok_or("Select an authored page")?;
        let (mut blocks, library) = outline::outline(source, target, master)?;
        let sheets = library["sheets"].as_array().unwrap();
        if variant.is_some() || time != 0. || !sheets.iter().any(|p| p["id"] == target && p["master"] == name && p["ambiguous"] != true) {
            return Err("Master is not assigned to the selected page".into());
        }
        if sheets.iter().filter(|p| p["master"] == name).count() > 1 {
            prefix = format!("{target}__");
            for block in blocks.as_array_mut().unwrap().iter_mut().skip(1) {
                if let Some(id) = block["id"].as_str().filter(|s| !s.is_empty()) {
                    let rendered = format!("{prefix}{id}");
                    block["authoredId"] = json!(id);
                    block["id"] = json!(rendered);
                }
            }
        }
        master_outline = Some((blocks, library));
    }
    let edits::SourceIndex {
        mut positions,
        variants,
        pages,
    } = edits::index_for(source, master)?;
    if !prefix.is_empty() {
        positions = positions.into_iter().map(|(id, pos)| (format!("{prefix}{id}"), pos)).collect();
    }
    let mut inserted = None;
    let edited;
    let source = if patch {
        if time != 0. || variant.is_some() {
            return Err("Edit at time zero on the default artboard".into());
        }
        let revision = format!("{:x}", Sha256::digest(source.as_bytes()));
        if payload["expected_revision"] != revision {
            return Err("Source revision changed".into());
        }
        let ops = payload["patches"].as_array().ok_or("Expected patches")?;
        if let [op] = ops.as_slice() {
            if op["op"] == "insert-frame" {
                let page = op["page_id"].as_str().ok_or("Expected page ID")?;
                let at = pages.get(master.unwrap_or(page)).ok_or("Select an authored page")?;
                let (updated, id) = edits::insert(source, *at, op)?;
                inserted = Some((page, format!("{prefix}{id}"), updated));
            }
        }
        if let Some((_, _, updated)) = &inserted {
            updated.as_str()
        } else {
            let id = payload["patches"][0]["node_id"]
                .as_str()
                .ok_or("Missing node ID")?;
            edited = edits::apply(source, &positions, id, ops)?;
            edited.as_str()
        }
    } else {
        source
    };
    let doc = gsl_syntax::parse_document_with_options(source, variant, time)?;
    let index = match payload.get("page") {
        None => 0,
        Some(v) => v.as_u64().ok_or("Expected zero-based page index")? as usize,
    };
    // Creating a heading can add a contents page before the edited page.
    let index = match payload["page_id"].as_str() {
        Some(id) => doc
            .pages
            .iter()
            .position(|page| page.id == id)
            .ok_or("Page not found")?,
        _ => index,
    };
    let page = doc.pages.get(index).ok_or("Page not found")?;
    let gir: Value = serde_json::from_str(&gsl_gir::validated_gir(&doc, source, ".")?)
        .map_err(|e| e.to_string())?;
    let svg = gsl_gir::document_to_svg_at(&doc, Some(&index.to_string()), root)?;
    if time != 0. || variant.is_some() {
        positions.clear()
    }
    fn visible_ids<'a>(
        nodes: &'a [gsl_syntax::NodeAst],
        ids: &mut std::collections::HashSet<&'a str>,
    ) {
        for node in nodes {
            ids.insert(&node.id);
            visible_ids(&node.children, ids);
        }
    }
    let mut ids = std::collections::HashSet::new();
    for layer in &page.layers {
        visible_ids(&layer.nodes, &mut ids)
    }
    positions.retain(|id, _| ids.contains(id.as_str()));
    if let Some((target, id, _)) = &inserted {
        if *target != page.id || !ids.contains(id.as_str()) {
            return Err("Frame must be on the selected page".into());
        }
    } else if patch
        && !positions.contains_key(payload["patches"][0]["node_id"].as_str().unwrap_or(""))
    {
        return Err("Object is not on the selected page".into());
    }
    let mut result = json!({"ok":true,"document_id":doc.id,"pages":doc.pages.len(),"page":index,
        "page_id":page.id,"variants":variants,"warnings":[],"revision":gir["source_hash"],"svg":svg,
        "editable":positions.iter().filter_map(|(id,g)|g.at.is_some().then_some(id)).collect::<Vec<_>>(),
        "typography":positions.iter().filter(|(_,g)|!g.typography.is_empty()).map(|(id,g)|(id.clone(),json!(g.typography.keys().collect::<Vec<_>>()))).collect::<serde_json::Map<_,_>>(),
        "resizable":positions.iter().filter_map(|(id,g)|g.size.is_some().then_some(id)).collect::<Vec<_>>(),"gir":gir});
    if patch {
        result["inserted"] = json!(inserted.as_ref().map(|(_, id, _)| id));
        result["source"] = json!(source)
    } else {
        result["overflow"] = json!(pages::overflow(&result["gir"]));
        if time == 0. && variant.is_none() {
            let (blocks, styles) = match master_outline {
                Some(outline) => outline,
                None => outline::outline(source, &page.id, None)?,
            };
            result["editingMaster"] = json!(master);
            result["masterPrefix"] = json!(prefix);
            result["blocks"] = blocks;
            if doc.gsl_version == "0.8" {
                result["styles"] = styles;
            }
        }
        result["canInsert"] =
            json!(time == 0. && variant.is_none() && pages.contains_key(master.unwrap_or(&page.id)));
        result["fieldFrames"] = json!(positions
            .iter()
            .filter_map(|(id, g)| g.field_at.map(|_| id))
            .collect::<Vec<_>>());
        result["literals"] = json!(edits::literals(source, &positions));
    }
    Ok(result)
}

fn header<'a>(request: &'a Request, name: &'static str) -> Option<&'a str> {
    request
        .headers()
        .iter()
        .find(|h| h.field.equiv(name))
        .map(|h| h.value.as_str())
}
fn send(req: Request, status: u16, mime: &str, body: &str) {
    let mut response = Response::from_string(body).with_status_code(status);
    for (key,value) in [
        ("Content-Type",mime),("Cache-Control","no-store"),("X-Content-Type-Options","nosniff"),
        ("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"),
    ]{
        response.add_header(Header::from_bytes(key,value).unwrap());
    }
    let _ = req.respond(response);
}
fn fail(req: Request, status: u16, msg: &str) {
    send(
        req,
        status,
        "application/json",
        &json!({"ok":false,"error":msg}).to_string(),
    )
}

struct Studio<'a> {
    host: String,
    root: Option<&'a Path>,
    html: String,
    script: String,
    config: String,
}
impl Studio<'_> {
    fn handle(&self, mut req: Request) {
        if header(&req, "Host") != Some(self.host.as_str())
            || header(&req, "Origin").is_some_and(|s| s != format!("http://{}", self.host))
        {
            return fail(req, 403, "Use the local Studio URL");
        }
        let patch = match (req.method(), req.url()) {
            (&Method::Get, "/" | "/index.html") => {
                return send(req, 200, "text/html; charset=utf-8", &self.html)
            }
            (&Method::Get, "/studio.js") => {
                return send(req, 200, "text/javascript; charset=utf-8", &self.script)
            }
            (&Method::Get, "/api/studio") => {
                return send(req, 200, "application/json", &self.config)
            }
            (
                &Method::Post,
                "/api/assets" | "/api/compile" | "/api/pages" | "/api/preflight" | "/api/pdf" | "/api/proof" | "/api/layout"
                | "/api/batch",
            ) => false,
            (&Method::Post, "/api/patch") => true,
            _ => return fail(req, 404, "Unknown Studio route"),
        };
        if header(&req, "Content-Type").and_then(|s| s.split(';').next())
            != Some("application/json")
        {
            return fail(req, 415, "Expected application/json");
        }
        if req.body_length().is_some_and(|n| n > LIMIT) {
            return fail(req, 413, "Request exceeds 5 MiB");
        }
        let mut body = vec![];
        if req
            .as_reader()
            .take(LIMIT as u64 + 1)
            .read_to_end(&mut body)
            .is_err()
        {
            return fail(req, 400, "Cannot read request");
        }
        if body.len() > LIMIT {
            return fail(req, 413, "Request exceeds 5 MiB");
        }
        let Ok(value) = serde_json::from_slice::<Value>(&body) else {
            return fail(req, 400, "Invalid JSON");
        };
        if matches!(
            req.url(),
            "/api/preflight" | "/api/pdf" | "/api/proof" | "/api/layout" | "/api/batch"
        ) {
            let export = req.url() == "/api/pdf";
            if let Err(e) = edits::index(value["source"].as_str().unwrap_or("")) {
                return fail(req, 400, &e);
            }
            match super::print::studio(&value, self.root, req.url()) {
                Ok(bytes) => {
                    let mime = if export {
                        "application/pdf"
                    } else {
                        "application/json"
                    };
                    let response = Response::from_data(bytes)
                        .with_header(Header::from_bytes("Content-Type", mime).unwrap())
                        .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap());
                    let _ = req.respond(response);
                }
                Err(err) => fail(req, 400, &err.to_string()),
            }
            return;
        }
        let result = if req.url() == "/api/assets" {
            assets::links(&value, self.root)
        } else if req.url() == "/api/pages" {
            pages::render(&value, self.root)
        } else {
            compile(&value, patch, self.root)
        };
        match result {
            Ok(response) => send(req, 200, "application/json", &response.to_string()),
            Err(e) => fail(req, 400, &e),
        }
    }
}
pub(super) fn run(args: &[String]) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let mut port = 8765u16;
    let mut input = None;
    let mut args = args.iter();
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--port" => port = args.next().ok_or("Expected port")?.parse()?,
            file if !file.starts_with('-') && input.is_none() => {
                input = Some(Path::new(file).canonicalize()?)
            }
            _ => return Err(format!("Unexpected Studio option {arg}").into()),
        }
    }
    let mut examples = json!({"Poster":POSTER,"Motion":MOTION,"Journal":JOURNAL,"Fieldnotes":include_str!("../../../../examples/adaptive/fieldnotes.gsl"),"Harbour":include_str!("../../../../examples/adaptive/harbour.gsl"),"Dictionaries":include_str!("../../../../examples/adaptive/dictionaries.gsl"),"Thread":include_str!("../../../../examples/adaptive/thread.gsl"),"Columns":include_str!("../../../../examples/adaptive/columns.gsl"),"Guide":include_str!("../../../../examples/adaptive/guide.gsl"),"Accents":include_str!("../../../../examples/adaptive/accents.gsl"),"Crossings":include_str!("../../../../examples/adaptive/crossings.gsl"),"Faces":include_str!("../../../../examples/adaptive/faces.gsl"),"Context":include_str!("../../../../examples/adaptive/context.gsl"),"Inline":include_str!("../../../../examples/adaptive/inline.gsl"),"Bidi":include_str!("../../../../examples/adaptive/bidi.gsl"),"Languages":include_str!("../../../../examples/adaptive/languages.gsl"),"Shore":include_str!("../../../../examples/adaptive/shore.gsl"),"Express":include_str!("../../../../examples/adaptive/express.gsl"),"Platform":include_str!("../../../../examples/adaptive/platform.gsl"),"Greetings":include_str!("../../../../examples/adaptive/greetings.gsl"),"Transit":include_str!("../../../../examples/adaptive/transit.gsl"),"Waves":include_str!("../../../../examples/adaptive/waves.gsl"),"Harvest":include_str!("../../../../examples/adaptive/harvest.gsl"),"River":include_str!("../../../../examples/adaptive/river.gsl"),"Ruby":include_str!("../../../../examples/adaptive/ruby.gsl"),"Vertical":include_str!("../../../../examples/adaptive/vertical.gsl"),"Margins":include_str!("../../../../examples/adaptive/margins.gsl"),"Axes":include_str!("../../../../examples/adaptive/axes.gsl"),"Balance":include_str!("../../../../examples/adaptive/balance.gsl"),"Masters":include_str!("../../../../examples/adaptive/masters.gsl"),"Styles":include_str!("../../../../examples/adaptive/styles.gsl"),"Spreads":include_str!("../../../../examples/adaptive/spreads.gsl"),"Table":include_str!("../../../../examples/adaptive/table.gsl"),"Reference":include_str!("../../../../examples/adaptive/reference.gsl"),"Chapters":include_str!("../../../../examples/adaptive/chapters.gsl"),"Reader":include_str!("../../../../examples/adaptive/reader.gsl"),"Contents":include_str!("../../../../examples/adaptive/contents.gsl"),"Pagination":include_str!("../../../../examples/adaptive/paginate.gsl"),
        "Workshop pass":include_str!("../../../../examples/vdp_certificates/pass.gsl"),
        "Certificate":include_str!("../../../../examples/vdp_certificates/certificate.gsl")});
    if let Some(path) = &input {
        if !path.is_file() || path.metadata()?.len() > LIMIT as u64 {
            return Err("Expected a source file up to 5 MiB".into());
        }
        examples["Project"] = json!(fs::read_to_string(path)?);
    }
    let (before, rest) = HTML.split_once("<script>").ok_or("Missing editor script")?;
    let (script, after) = rest.split_once("</script>").ok_or("Missing script end")?;
    let html = format!("{before}<script src=\"/studio.js\" data-engine=\"rust\"></script>{after}");
    let server = Server::http(("127.0.0.1", port))?;
    let project = input.as_ref().map(|path| {
        format!("{:x}", Sha256::digest(path.as_os_str().as_encoded_bytes()))
    });
    let studio = Studio {
        host: server.server_addr().to_string(),
        root: input.as_deref().and_then(Path::parent),
        html,
        script: script.replace("/* ADVANCED_STUDIO */", concat!(include_str!("studio/assets.js"), "\n", include_str!("studio/history.js"), "\n", include_str!("studio/masters.js"), "\n", include_str!("studio/styles.js"), "\n", include_str!("studio/pages.js"), "\n", include_str!("studio/paths.js"), "\n", include_str!("studio/advanced.js"))),
        config: json!({"project":project,"examples":examples,"initial":if input.is_some(){"Project"}else{"Poster"}})
            .to_string(),
    };
    println!("GSL Studio http://{}", studio.host);
    std::io::stdout().flush()?;
    for req in server.incoming_requests() {
        studio.handle(req)
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn master_edits_are_explicit_and_scoped_to_the_assigned_master() {
        let source = include_str!("../../../../examples/adaptive/masters.gsl");
        let mut request = json!({"source":source, "page_id":"morning"});
        let page = compile(&request, false, None).unwrap();
        assert!(page["typography"]["morning__imprint"].is_null());
        request["edit_master"] = json!("stationery");
        let master = compile(&request, false, None).unwrap();
        assert!(master["typography"]["morning__imprint"].is_array());
        assert!(master["typography"]["dawn"].is_null());
        assert_eq!(master["blocks"][1]["authoredId"], "band");
        request["expected_revision"] = master["revision"].clone();
        request["patches"] = json!([{"op":"set-prop", "node_id":"dawn", "property":"fill", "value":"#ffaa44"}]);
        assert!(compile(&request, true, None).is_err());
        request["edit_master"] = json!("absent");
        assert!(compile(&request, false, None).is_err());
    }

    #[test]
    fn studio_samples_and_selects_artboards() {
        let preview = compile(&json!({"source":MOTION,"time":1}), false, None).unwrap();
        assert!(preview["svg"]
            .as_str()
            .unwrap()
            .contains("id=\"band\" x=\"34\""));
        assert_eq!(preview["editable"], json!([]));
        let poster = compile(&json!({"source":POSTER,"variant":"square"}), false, None).unwrap();
        assert_eq!(poster["variants"], json!(["square"]));
        assert_eq!(poster["gir"]["document"]["size_mm"][0].as_f64(), Some(140.));
        let journal = compile(&json!({"source":JOURNAL,"page":1}), false, None).unwrap();
        assert_eq!(journal["page_id"], "inside");
        assert_eq!(journal["editable"], json!(["continuation"]));
        assert!(compile(&json!({"source":JOURNAL,"page":2}), false, None).is_err());
        assert!(compile(&json!({"source":MOTION,"time":-1}), false, None).is_err());
    }

    #[test]
    fn edit_text_preserves_comments_and_expressions() {
        let src = r#"@version 0.8; document d {page p {text t {content:"Été";font-family:"Noto Sans"; // keep
            size:40mm 20mm; font-size:calc(10pt + 2pt);}}}"#;
        let initial = compile(&json!({"source":src}), false, None).unwrap();
        let mut body = json!({"source":src,"expected_revision":initial["revision"],"patches":[
            {"op":"set-prop","node_id":"t","property":"font-family","value":"DejaVu Serif"},
            {"op":"set-prop","node_id":"t","property":"text-align","value":"right"}]});
        let result = compile(&body, true, None).unwrap();
        let updated = result["source"].as_str().unwrap();
        assert!(updated.contains("font-family:\"DejaVu Serif\"; // keep"));
        assert!(updated.contains("text-align: right;"));
        assert!(updated.contains("calc(10pt + 2pt)"));
        for (key, value) in [
            ("font-family", "x\";size:10mm 10mm;"),
            ("font-size", "14pt"),
            ("line-height", "NaN"),
            ("text-align", "right"),
        ] {
            body["patches"][0]["property"] = json!(key);
            body["patches"][0]["value"] = json!(value);
            assert!(compile(&body, true, None).is_err(), "{key}");
        }
    }

    #[test]
    fn publishing_fields_round_trip_without_changing_comments() {
        let source = r#"@version 0.8; document d {page p {
            text t {at:1mm 2mm; size:80mm 20mm; content:"See "; page-ref: // keep this
                item; }
            text item {size:60mm 10mm;content:"Île";heading-level:1;}
        }}"#;
        let edit = |src: &str, kind: &str, value: &str| {
            let revision = format!("{:x}", Sha256::digest(src.as_bytes()));
            compile(
                &json!({"source":src,"expected_revision":revision,
                "patches":[{"node_id":"t","op":"set-prop","property":"publishing","value":{"kind":kind,"value":value}}]}),
                true,
                None,
            )
        };
        let changed = edit(source, "title-ref", "item").unwrap();
        let updated = changed["source"].as_str().unwrap();
        assert!(updated.contains("// keep this"));
        assert!(!updated.contains("page-ref"));
        assert_eq!(
            changed["gir"]["document"]["pages"][0]["layers"][0]["nodes"][0]["text"]["content"],
            "See Île"
        );
        let plain = edit(updated, "", "").unwrap();
        assert!(!plain["source"].as_str().unwrap().contains("title-ref"));
        for (key, value) in [
            ("href", "bad"),
            ("page-number", "wrong"),
            ("heading-level", "0"),
            ("footnote", "no collector"),
            ("page-ref", "p;opacity:0"),
            ("toc", "true"),
        ] {
            assert!(edit(source, key, value).is_err(), "{key}");
        }
    }

    #[test]
    fn adding_a_heading_follows_the_edited_page_after_contents_expand() {
        let src = r#"@version 0.8; document d {page index {
            text contents {size:100mm 6mm; font-size:10pt; toc:true;paginate:true;}
        } page body {
            text a {size:100mm 10mm;content:"One";heading-level:1;}
            text b {size:100mm 10mm;content:"Two";}
        }}"#;
        let revision = format!("{:x}", Sha256::digest(src.as_bytes()));
        let result=compile(&json!({"source":src,"expected_revision":revision,"page":1,"page_id":"body",
            "patches":[{"node_id":"b","op":"set-prop","property":"publishing","value":{"kind":"heading-level","value":"2"}}]}),true,None).unwrap();
        assert_eq!(result["page"], 2);
        assert_eq!(result["page_id"], "body");
    }

    #[test]
    fn chapter_inspector_only_changes_authored_fields() {
        let src = include_str!("../../../../examples/adaptive/chapters.gsl");
        let initial = compile(&json!({"source":src}), false, None).unwrap();
        assert_eq!(initial["literals"]["jump"]["title-ref"], "bay");
        let edit = |id: &str, key: &str, value: &str| {
            compile(
                &json!({"source":src,"expected_revision":initial["revision"],
                "patches":[{"op":"set-prop","node_id":id,"property":key,"value":value}]}),
                true,
                None,
            )
        };
        let changed = edit("jump", "title-ref", "chapter").unwrap();
        let text = &changed["gir"]["document"]["pages"][0]["layers"][0]["nodes"][2]["text"];
        assert_eq!(text["content"], "Explore  /  North shore");
        assert_eq!(text["link_page"], 2);
        for (id, key, value) in [
            ("panel", "radius", "-1mm"),
            ("panel", "stroke-width", "NaNmm"),
            ("panel", "stroke", "#f00"),
            ("jump", "title-ref", "bay;opacity:0"),
            ("jump", "radius", "2mm"),
            ("title", "heading-level", "1"),
        ] {
            assert!(edit(id, key, value).is_err(), "{key}");
        }
    }

    #[test]
    fn edit_reader_uses_authored_text_and_validates_appearance() {
        let src = include_str!("../../../../examples/adaptive/reader.gsl");
        let initial = compile(&json!({"source":src,"page":2}), false, None).unwrap();
        assert_eq!(
            initial["literals"]["reading"]["content"],
            "We measure the water at dawn."
        );
        let mut body = json!({"source":src,"page":2,"expected_revision":initial["revision"],"patches":[
            {"op":"set-prop","node_id":"reading","property":"content","value":"Water"},
            {"op":"set-prop","node_id":"reading","property":"fill","value":"#1280af"},
            {"op":"set-prop","node_id":"reading","property":"rotate","value":"5deg"},
            {"op":"set-prop","node_id":"reading","property":"opacity","value":"0.6"},
            {"op":"set-prop","node_id":"reading","property":"href","value":"#sources"}]});
        let result = compile(&body, true, None).unwrap();
        let node = &result["gir"]["document"]["pages"][2]["layers"][0]["nodes"][1];
        assert_eq!(node["text"]["content"], "Water [1]");
        assert_eq!(node["text"]["link_page"], 4);
        assert_eq!(node["fill"]["channels"], json!([18, 128, 175]));
        assert_eq!(node["rotate_deg"], 5.);
        assert_eq!(node["opacity"], 0.6);
        for (index, value) in ["bad\";", "#abc", "infdeg", "2", "file:///etc"]
            .iter()
            .enumerate()
        {
            let original = body["patches"][index]["value"].take();
            body["patches"][index]["value"] = json!(value);
            assert!(compile(&body, true, None).is_err());
            body["patches"][index]["value"] = original;
        }
    }

    #[test]
    fn drag_only_replaces_the_selected_numeric_tokens() {
        let src = r#"@version 0.8;
document d {page p {
    text caption {content:"Été
東京 at:2mm 3mm;";}
    rect r { at: 2mm // keep this comment
      3mm; size:10mm 10mm; }
    group row {size:20mm 20mm;rect child {at:1mm 2mm;size:5mm 5mm;}layout:flex;}
    rect moving {at:tween(0mm,5mm,0,1) 1mm;size:1mm 1mm;}
}}"#;
        let initial = compile(&json!({"source":src}), false, None).unwrap();
        assert_eq!(initial["editable"], json!(["r"]));
        let mut edit = json!({"source":src,"expected_revision":initial["revision"],
            "patches":[{"op":"set-prop","node_id":"r","property":"at","value":"-1mm 5.5mm"}]});
        let updated = compile(&edit, true, None).unwrap();
        assert_eq!(
            updated["source"],
            src.replace("2mm //", "-1mm //")
                .replace("3mm; size", "5.5mm; size")
        );
        assert_ne!(updated["revision"], initial["revision"]);
        assert!(updated["svg"]
            .as_str()
            .unwrap()
            .contains("id=\"r\" x=\"-1\" y=\"5.5\""));
        let mut resize = edit.clone();
        resize["patches"]
            .as_array_mut()
            .unwrap()
            .push(json!({"op":"set-prop","node_id":"r","property":"size","value":"15mm 12mm"}));
        let both = compile(&resize, true, None).unwrap();
        assert_eq!(
            both["source"],
            updated["source"]
                .as_str()
                .unwrap()
                .replace("size:10mm 10mm", "size:15mm 12mm")
        );
        resize["patches"][1]["value"] = json!("0mm 1mm");
        assert!(compile(&resize, true, None).is_err());
        for id in ["child", "moving", "missing"] {
            edit["patches"][0]["node_id"] = json!(id);
            assert!(compile(&edit, true, None).is_err());
        }
        edit["patches"][0]["node_id"] = json!("r");
        edit["source"] = updated["source"].clone();
        assert!(compile(&edit, true, None).unwrap_err().contains("revision"));
    }
}
