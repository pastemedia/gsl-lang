//! Loopback-only editor. Project files are read once and changes stay in the browser.
mod edits;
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

fn compile(payload: &Value, patch: bool, root: Option<&Path>) -> Result<Value, String> {
    let source = payload["source"].as_str().ok_or("Expected GSL source")?;
    let time = payload
        .get("time")
        .map_or(Some(0.), Value::as_f64)
        .ok_or("Expected numeric time")?;
    let variant = payload
        .get("variant")
        .map_or(Some(""), Value::as_str)
        .ok_or("Expected variant name")?;
    let variant = (!variant.is_empty()).then_some(variant);
    let (mut positions, variants) = edits::index(source)?;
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
        let id = payload["patches"][0]["node_id"]
            .as_str()
            .ok_or("Missing node ID")?;
        edited = edits::apply(source, &positions, id, ops)?;
        edited.as_str()
    } else {
        source
    };
    let doc = gsl_syntax::parse_document_with_options(source, variant, time)?;
    let index = match payload.get("page") {
        None => 0,
        Some(v) => v.as_u64().ok_or("Expected zero-based page index")? as usize,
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
    if patch && !positions.contains_key(payload["patches"][0]["node_id"].as_str().unwrap_or("")) {
        return Err("Object is not on the selected page".into());
    }
    let mut result = json!({"ok":true,"document_id":doc.id,"pages":doc.pages.len(),"page":index,
        "page_id":page.id,"variants":variants,"warnings":[],"revision":gir["source_hash"],"svg":svg,
        "editable":positions.iter().filter_map(|(id,g)|g.at.is_some().then_some(id)).collect::<Vec<_>>(),
        "typography":positions.iter().filter(|(_,g)|!g.typography.is_empty()).map(|(id,g)|(id.clone(),json!(g.typography.keys().collect::<Vec<_>>()))).collect::<serde_json::Map<_,_>>(),
        "resizable":positions.iter().filter_map(|(id,g)|g.size.is_some().then_some(id)).collect::<Vec<_>>(),"gir":gir});
    if patch {
        result["source"] = json!(source)
    } else {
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
    script: &'a str,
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
                return send(req, 200, "text/javascript; charset=utf-8", self.script)
            }
            (&Method::Get, "/api/studio") => {
                return send(req, 200, "application/json", &self.config)
            }
            (
                &Method::Post,
                "/api/compile" | "/api/preflight" | "/api/pdf" | "/api/proof" | "/api/layout"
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
        match compile(&value, patch, self.root) {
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
    let mut examples = json!({"Poster":POSTER,"Motion":MOTION,"Journal":JOURNAL,"Chapters":include_str!("../../../../examples/adaptive/chapters.gsl"),"Reader":include_str!("../../../../examples/adaptive/reader.gsl"),"Contents":include_str!("../../../../examples/adaptive/contents.gsl"),"Pagination":include_str!("../../../../examples/adaptive/paginate.gsl"),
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
    let studio = Studio {
        host: server.server_addr().to_string(),
        root: input.as_deref().and_then(Path::parent),
        html,
        script,
        config: json!({"examples":examples,"initial":if input.is_some(){"Project"}else{"Poster"}})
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
