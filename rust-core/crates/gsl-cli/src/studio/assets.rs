//! Inspect authored image sources independently of page rendering. Keep byte
//! ranges on the server so relinking preserves formatting and Unicode text.
use gsl_syntax::{tokenize_with_offsets, TokenKind as K};
use image::{ImageFormat, ImageReader};
use serde_json::{json, Value};
use std::{collections::BTreeMap, io::BufReader, path::Path};

fn inspect(root: Option<&Path>, name: &str) -> Result<String, &'static str> {
    let root = root.ok_or("Open a project file")?;
    if name.is_empty()
        || name.contains("{{")
        || name.starts_with('/')
        || name.contains(['"', '\\', ':'])
        || name.chars().any(char::is_control)
        || name.split('/').any(|s| s == "..")
    {
        return Err("Use a project-relative path");
    }
    let file = root.join(name).canonicalize().map_err(|_| "Missing file")?;
    if !file.starts_with(root) || !file.is_file() {
        return Err("Expected a project file");
    }
    let input = std::fs::File::open(file).map_err(|_| "Cannot read file")?;
    let reader = ImageReader::new(BufReader::new(input))
        .with_guessed_format()
        .map_err(|_| "Cannot read file")?;
    let kind = match reader.format() {
        Some(ImageFormat::Png) => "PNG",
        Some(ImageFormat::Jpeg) => "JPEG",
        _ => return Err("Expected PNG or JPEG"),
    };
    let (w, h) = reader
        .into_dimensions()
        .map_err(|_| "Invalid image header")?;
    Ok(format!("{kind} · {w} × {h} px"))
}

pub(super) fn links(payload: &Value, root: Option<&Path>) -> Result<Value, String> {
    let source = payload["source"].as_str().ok_or("Expected GSL source")?;
    let (tokens, offsets) = tokenize_with_offsets(source)?;
    let mut paths = BTreeMap::<&str, Vec<usize>>::new();
    let mut dynamic = 0;
    for (i, t) in tokens.windows(7).enumerate() {
        if t[0].kind != K::Ident
            || t[0].lexeme != "src"
            || t[1].kind != K::Colon
            || t[2].kind != K::Ident
            || t[2].lexeme != "asset"
            || t[3].kind != K::LParen
            || t[4].kind != K::String
            || t[5].kind != K::RParen
            || t[6].kind != K::Semicolon
        {
            continue;
        }
        let name = t[4].lexeme.as_str();
        if name.contains("{{") {
            dynamic += 1;
            continue;
        }
        paths.entry(name).or_default().push(i + 4);
        if paths.len() > 512 {
            return Err("At most 512 distinct image links can be inspected".into());
        }
    }
    if let Some(changes) = payload.get("changes") {
        let changes = changes
            .as_object()
            .filter(|v| !v.is_empty())
            .ok_or("Choose replacements")?;
        let mut edits = Vec::new();
        for (old, value) in changes {
            let uses = paths.get(old.as_str()).ok_or("Image link changed")?;
            let new = value.as_str().ok_or("Expected replacement path")?;
            inspect(root, new).map_err(|e| format!("{old} — {e}"))?;
            for &index in uses {
                edits.push((offsets[index] + 1, old.len(), new));
            }
        }
        edits.sort_unstable_by_key(|e| e.0);
        let mut updated = String::new();
        let mut cursor = 0;
        for (start, len, new) in edits {
            if updated.len() + start - cursor + new.len() > super::LIMIT {
                return Err("Relinked source exceeds 5 MiB".into());
            }
            updated.push_str(&source[cursor..start]);
            updated.push_str(new);
            cursor = start + len;
        }
        updated.push_str(&source[cursor..]);
        if serde_json::to_string(&json!({"source":updated}))
            .unwrap()
            .len()
            > super::LIMIT
        {
            return Err("Relinked source exceeds Studio request limit".into());
        }
        return Ok(json!({"ok":true,"source":updated}));
    }
    let links: Vec<_> = paths
        .into_iter()
        .map(|(name, uses)| {
            let status = inspect(root, name);
            json!({"path":name, "count":uses.len(), "line":tokens[uses[0]].line,
            "available":status.is_ok(), "detail":status.unwrap_or_else(String::from)})
        })
        .collect();
    Ok(json!({"ok":true, "links":links, "dynamic":dynamic}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn relink_only_literal_image_paths_in_one_pass() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().canonicalize().unwrap();
        for name in ["a.png", "b.png"] {
            image::RgbImage::new(3, 4).save(root.join(name)).unwrap();
        }
        let src = r#"// src:asset("a.png");
            text t { content:"✨"; } image i { src:asset( "a.png" ); }
            image j { src: asset("b.png"); } image k {src:asset("a.png");}
            image v { src:asset("{{photo}}"); } output {output-intent:asset("a.png");}"#;
        let mut req = json!({"source":src});
        let scan = links(&req, Some(&root)).unwrap();
        assert_eq!(scan["dynamic"], 1);
        assert_eq!(scan["links"][0]["count"], 2);
        assert_eq!(scan["links"][0]["detail"], "PNG · 3 × 4 px");
        req["changes"] = json!({"a.png":"b.png", "b.png":"a.png"});
        let result = links(&req, Some(&root)).unwrap();
        assert_eq!(
            result["source"],
            src.replace("src:asset( \"a.png\"", "src:asset( \"b.png\"")
                .replace("src: asset(\"b.png\"", "src: asset(\"a.png\"")
                .replace("k {src:asset(\"a.png\"", "k {src:asset(\"b.png\"")
        );
        std::fs::write(root.join("data.txt"), "test").unwrap();
        for bad in ["../a.png", "/a.png", "x\";", "missing.png", "data.txt"] {
            req["changes"]["b.png"] = json!(bad);
            assert!(links(&req, Some(&root)).is_err());
        }
    }

    #[cfg(unix)]
    #[test]
    fn reject_links_outside_the_project() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join("project");
        std::fs::create_dir(&root).unwrap();
        let image = dir.path().join("outside.png");
        image::RgbImage::new(1, 1).save(&image).unwrap();
        std::os::unix::fs::symlink(image, root.join("link.png")).unwrap();
        assert_eq!(
            inspect(Some(&root), "link.png").unwrap_err(),
            "Expected a project file"
        );
    }
}
