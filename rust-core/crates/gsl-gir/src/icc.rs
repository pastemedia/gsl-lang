//! Validate the exact profile bytes later embedded by the PDF writer.
use moxcms::{ColorProfile, ProfileText};
use serde_json::Value;
use std::{fs, path::Path};

pub struct Profiles {
    pub rgb: Vec<u8>,
    pub output: Option<(Vec<u8>, String)>,
    pub pdfx: bool,
}

fn load(root: Option<&Path>, path: Option<&str>, default: &[u8]) -> Result<Vec<u8>, String> {
    let Some(name) = path else {
        return Ok(default.to_vec());
    };
    let root = root.ok_or("ICC assets need a project directory")?;
    let invalid = || format!("Missing or unsafe ICC asset '{name}'");
    if Path::new(name).is_absolute() {
        return Err(invalid());
    }
    let file = root.join(name).canonicalize().map_err(|_| invalid())?;
    if !file.starts_with(root)
        || !file.is_file()
        || file.metadata().map_err(|_| invalid())?.len() > 16 * 1024 * 1024
    {
        return Err(invalid());
    }
    fs::read(file).map_err(|_| invalid())
}

fn validate(data: &[u8], output: bool) -> Result<String, String> {
    if data.len() < 132
        || data[..4] != (data.len() as u32).to_be_bytes()
        || &data[36..40] != b"acsp"
        || !matches!(data[8], 2 | 4)
        || !matches!(&data[20..24], b"XYZ " | b"Lab ")
    {
        return Err("Invalid ICC profile header or size".into());
    }
    let profile =
        ColorProfile::new_from_slice(data).map_err(|e| format!("Invalid ICC profile: {e}"))?;
    if output {
        if &data[12..20] != b"prtrCMYK"
            || profile.lut_a_to_b_perceptual.is_none()
            || profile.lut_b_to_a_perceptual.is_none()
        {
            return Err("Expected a CMYK printer ICC profile with bidirectional tables".into());
        }
    } else if &data[16..20] != b"RGB "
        || !matches!(&data[12..16], b"mntr" | b"scnr" | b"prtr" | b"spac")
        || (profile.lut_a_to_b_perceptual.is_none()
            && (profile.red_trc.is_none()
                || profile.green_trc.is_none()
                || profile.blue_trc.is_none()))
    {
        return Err("Expected an RGB working ICC profile".into());
    }
    let name = match profile.description {
        Some(ProfileText::PlainString(s)) => s,
        Some(ProfileText::Description(d)) => d.ascii_string,
        Some(ProfileText::Localizable(v)) => {
            v.into_iter().next().map(|s| s.value).unwrap_or_default()
        }
        _ => String::new(),
    };
    Ok(name.trim_matches(char::from(0)).to_owned())
}

pub fn resolve(
    doc: &Value,
    press: &Value,
    root: Option<&Path>,
    pdfx: bool,
    require_output: bool,
) -> Result<Option<Profiles>, String> {
    let working = doc["working_profile"].as_str();
    let intent = press["output_intent"].as_str();
    if !pdfx && !require_output && working.is_none() && intent.is_none() {
        return Ok(None);
    }
    let rgb = load(
        root,
        working,
        include_bytes!("../../../../gsl/profiles/srgb.icc"),
    )?;
    validate(&rgb, false)?;
    let output = if pdfx || require_output || intent.is_some() {
        let data = load(
            root,
            intent,
            include_bytes!("../../../../gsl/profiles/default_cmyk.icc"),
        )?;
        let name = validate(&data, true)?;
        if name.trim().is_empty() {
            return Err("Missing printer profile description".into());
        }
        Some((data, name))
    } else {
        None
    };
    Ok(Some(Profiles { rgb, output, pdfx }))
}
