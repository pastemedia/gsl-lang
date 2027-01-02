use super::{interchange, prop_val, NodeAst};
use base64::{engine::general_purpose::STANDARD, Engine};
use std::path::Path;

pub(super) fn embed(node: &NodeAst, base: Option<&Path>) -> Result<String, String> {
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
    Ok(format!(
        "data:image/{mime};base64,{}",
        STANDARD.encode(bytes)
    ))
}

pub(super) fn aspect_ratio(node: &NodeAst) -> Result<String, String> {
    let mode = match prop_val(node, "fit").unwrap_or("contain") {
        "contain" => "meet",
        "cover" => "slice",
        "stretch" | "fill" => return Ok("none".into()),
        _ => return Err(format!("Unsupported image fit on {}", node.id)),
    };
    let mut x = "Mid";
    let mut y = "Mid";
    for part in prop_val(node, "crop-anchor").unwrap_or("center").split('-') {
        match part {
            "left" => x = "Min",
            "right" => x = "Max",
            "top" => y = "Min",
            "bottom" => y = "Max",
            _ => (),
        }
    }
    Ok(format!("x{x}Y{y} {mode}"))
}
