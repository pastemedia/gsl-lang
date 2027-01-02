//! Index literal coordinates in the original document, before expansion.
//! Use token byte ranges so comments and formatting survive a drag.
use gsl_syntax::{length_mm, tokenize_with_offsets, TokenKind as K};
use std::{collections::HashMap, ops::Range};

const PAINT_KEYS: [&str; 3] = ["fill", "opacity", "rotate"];
const SHAPE_KEYS: [&str; 3] = ["stroke", "stroke-width", "radius"];
const PUBLISHING_KEYS: [&str; 5] = [
    "heading-level",
    "running-heading",
    "page-number",
    "page-ref",
    "title-ref",
];
const TYPE_KEYS: [&str; 10] = [
    "content",
    "href",
    "footnote",
    "endnote",
    "font-family",
    "font-size",
    "font-weight",
    "line-height",
    "letter-spacing",
    "text-align",
];
type Position = [Range<usize>; 2];
#[derive(Default)]
pub(super) struct Geometry {
    pub typography: HashMap<&'static str, Range<usize>>,
    pub at: Option<Position>,
    pub size: Option<Position>,
}
pub(super) type Index = HashMap<String, Geometry>;

#[derive(Default)]
struct Block {
    id: Option<String>,
    geometry: Geometry,
    sizable: bool,
    managed: bool,
    children: Vec<(String, Geometry)>,
}

pub(super) fn index(source: &str) -> Result<(Index, Vec<String>), String> {
    let (tokens, offsets) = tokenize_with_offsets(source)?;
    let mut stack = Vec::<Block>::new();
    let mut positions = Index::new();
    let mut document = false;
    let mut variants = Vec::new();
    for (i, token) in tokens.iter().enumerate() {
        match token.kind {
            K::LBrace => {
                if stack.len() >= 96 {
                    return Err("Studio nesting limit exceeded".into());
                }
                let named = i >= 2
                    && matches!(tokens[i - 1].kind, K::Ident | K::String)
                    && matches!(tokens[i - 2].kind, K::Ident | K::AtIdent);
                let kind = if named {
                    tokens[i - 2].lexeme.as_str()
                } else if i > 0 {
                    tokens[i - 1].lexeme.as_str()
                } else {
                    ""
                };
                if stack.is_empty() {
                    if named && kind == "@variant" {
                        variants.push(tokens[i - 1].lexeme.clone())
                    }
                    document = matches!(kind, "document" | "@doc");
                }
                let id = (document
                    && named
                    && matches!(
                        kind,
                        "group"
                            | "rect"
                            | "circle"
                            | "ellipse"
                            | "path"
                            | "image"
                            | "text"
                            | "mask"
                            | "instance"
                            | "qrcode"
                            | "barcode"
                    ))
                .then(|| tokens[i - 1].lexeme.clone());
                let mut geometry = Geometry::default();
                if id.is_some() && matches!(kind, "rect" | "circle" | "ellipse" | "path" | "text") {
                    // Missing properties can be inserted immediately after the opening brace.
                    let start = offsets[i] + 1;
                    geometry.typography = PAINT_KEYS
                        .into_iter()
                        .chain(
                            TYPE_KEYS
                                .into_iter()
                                .chain(PUBLISHING_KEYS)
                                .filter(|_| kind == "text"),
                        )
                        .chain(
                            SHAPE_KEYS
                                .into_iter()
                                .filter(|k| kind != "text" && (*k != "radius" || kind == "rect")),
                        )
                        .map(|k| (k, start..start))
                        .collect();
                }
                stack.push(Block {
                    geometry,
                    id,
                    sizable: matches!(
                        kind,
                        "rect" | "image" | "text" | "group" | "ellipse" | "barcode"
                    ),
                    ..Block::default()
                });
            }
            K::Colon if i > 0 => {
                let Some(block) = stack.last_mut() else {
                    continue;
                };
                let key = tokens[i - 1].lexeme.as_str();
                if matches!(key, "page-ref" | "title-ref" | "toc") {
                    block.geometry.typography.remove("href");
                }
                if let Some(range) = block.geometry.typography.get_mut(key) {
                    let value = &tokens[i + 1];
                    if range.start == range.end
                        && tokens
                            .get(i + 2)
                            .is_some_and(|end| matches!(end.kind, K::Semicolon | K::RBrace))
                        && matches!(value.kind, K::Number | K::Ident | K::String | K::ColorHex)
                        && (!matches!(key, "content" | "footnote" | "endnote" | "href")
                            || value.kind == K::String)
                    {
                        let width =
                            value.lexeme.len() + if value.kind == K::String { 2 } else { 0 };
                        *range = offsets[i + 1]..offsets[i + 1] + width;
                    } else {
                        block.geometry.typography.remove(key);
                    }
                }
                match key {
                    "layout" | "flow" | "combine" => block.managed = true,
                    key @ ("at" | "size")
                        if block.id.is_some()
                            && i + 3 < tokens.len()
                            && matches!(tokens[i + 3].kind, K::Semicolon | K::RBrace)
                            && tokens[i + 1..=i + 2]
                                .iter()
                                .all(|t| t.kind == K::Number && length_mm(&t.lexeme).is_ok()) =>
                    {
                        let field = if key == "at" {
                            &mut block.geometry.at
                        } else if block.sizable {
                            &mut block.geometry.size
                        } else {
                            continue;
                        };
                        *field = Some(
                            [i + 1, i + 2].map(|j| offsets[j]..offsets[j] + tokens[j].lexeme.len()),
                        );
                    }
                    _ => (),
                }
            }
            K::RBrace => {
                let mut block = stack.pop().ok_or("Unmatched closing brace")?;
                block.geometry.typography.retain(|key, range| {
                    range.start != range.end
                        || (!PUBLISHING_KEYS.contains(key)
                            && !matches!(*key, "content" | "footnote" | "endnote"))
                });
                for (id, mut pos) in block.children {
                    if block.managed {
                        if pos.typography.is_empty() {
                            continue;
                        }
                        pos.at = None;
                        pos.size = None;
                    }
                    if positions.insert(id.clone(), pos).is_some() {
                        return Err(format!("Ambiguous node {id}"));
                    }
                }
                if let (Some(parent), Some(id)) = (stack.last_mut(), block.id) {
                    if block.geometry.at.is_some()
                        || block.geometry.size.is_some()
                        || !block.geometry.typography.is_empty()
                    {
                        parent.children.push((id, block.geometry));
                    }
                }
            }
            _ => (),
        }
    }
    if !stack.is_empty() {
        return Err("Unclosed block".into());
    }
    Ok((positions, variants))
}

pub(super) fn literals<'a>(
    source: &'a str,
    index: &Index,
) -> HashMap<String, HashMap<&'static str, &'a str>> {
    index
        .iter()
        .map(|(id, geo)| {
            let fields = geo
                .typography
                .iter()
                .filter_map(|(&key, range)| {
                    if PUBLISHING_KEYS.contains(&key) {
                        return Some((key, source.get(range.clone())?));
                    }
                    let value = source
                        .get(range.clone())?
                        .strip_prefix('"')?
                        .strip_suffix('"')?;
                    Some((key, value))
                })
                .collect();
            (id.clone(), fields)
        })
        .collect()
}

fn type_literal(key: &str, raw: &str) -> Result<String, String> {
    let value = raw.trim();
    let numeric = |min: f64, max: f64, unit: &str| -> Result<String, String> {
        let number = value
            .strip_suffix(unit)
            .and_then(|v| v.parse::<f64>().ok())
            .filter(|v| (min..=max).contains(v))
            .ok_or_else(|| format!("Invalid {key}"))?;
        Ok(format!("{number}{unit}"))
    };
    match key {
        "font-family"
            if !value.is_empty()
                && !value.contains(['"', '\\', '{', '}', ','])
                && !value.chars().any(char::is_control) =>
        {
            Ok(format!("\"{value}\""))
        }
        "content" | "footnote" | "endnote" if !raw.contains('"') => Ok(format!(r#""{raw}""#)),
        "href"
            if !value.contains('"')
                && (value.starts_with('#') || gsl_syntax::valid_web_link(value)) =>
        {
            Ok(format!(r#""{value}""#))
        }
        "heading-level" | "running-heading"
            if matches!(value, "1" | "2" | "3" | "4" | "5" | "6") =>
        {
            Ok(value.into())
        }
        "page-number" if matches!(value, "current" | "both" | "total") => Ok(value.into()),
        "title-ref" | "page-ref" => {
            let tokens = gsl_syntax::tokenize(value)?;
            if tokens
                .first()
                .is_some_and(|t| t.kind == K::Ident && t.lexeme == value)
            {
                Ok(value.into())
            } else {
                Err("Expected a single target identifier".into())
            }
        }
        "stroke-width" | "radius" => numeric(0., 10000., "mm"),
        "stroke" if value == "none" => Ok(value.into()),
        "fill" | "stroke"
            if value.len() == 7
                && value.starts_with('#')
                && value[1..].bytes().all(|c| c.is_ascii_hexdigit()) =>
        {
            Ok(value.to_owned())
        }
        "opacity" => numeric(0., 1., ""),
        "rotate" => numeric(-360., 360., "deg"),
        "font-size" => numeric(0.1, 1000., "pt"),
        "font-weight" => value
            .parse::<u16>()
            .ok()
            .filter(|v| (100..=900).contains(v))
            .map(|v| v.to_string())
            .ok_or("Invalid font weight".into()),
        "line-height" => numeric(0.5, 5., ""),
        "letter-spacing" => numeric(-100., 100., "pt"),
        "text-align" if matches!(value, "left" | "center" | "right") => Ok(value.into()),
        _ => Err(format!("Invalid {key}")),
    }
}

pub(super) fn apply(
    source: &str,
    positions: &Index,
    id: &str,
    ops: &[serde_json::Value],
) -> Result<String, String> {
    let geo = positions.get(id).ok_or("Expected an unmanaged frame")?;
    let mut replacements = Vec::new();
    if ops.is_empty() || ops.len() > 2 + geo.typography.len() {
        return Err("Expected one frame edit".into());
    }
    let mut seen = std::collections::HashSet::new();
    for op in ops {
        if op["node_id"] != id || op["op"] != "set-prop" {
            return Err("Edit one object at a time".into());
        }
        let key = op["property"].as_str().ok_or("Missing property")?;
        if !seen.insert(key) {
            return Err("Duplicate property edit".into());
        }
        if let Some(range) = geo.typography.get(key) {
            let value = type_literal(key, op["value"].as_str().ok_or("Missing text style")?)?;
            let edit = if range.start == range.end {
                format!(" {key}: {value};")
            } else {
                value
            };
            replacements.push((range.clone(), edit));
            continue;
        }
        let size = op["property"] == "size";
        let ranges = match op["property"].as_str() {
            Some("at") => &geo.at,
            Some("size") => &geo.size,
            _ => return Err("Property is computed or unavailable".into()),
        }
        .as_ref()
        .ok_or("Expected literal frame geometry")?;
        let values = op["value"]
            .as_str()
            .ok_or("Expected coordinates")?
            .split_whitespace()
            .collect::<Vec<_>>();
        if values.len() != 2 {
            return Err("Expected two lengths".into());
        }
        for (range, raw) in ranges.iter().zip(values) {
            let mm = length_mm(raw)?;
            if !mm.is_finite() || mm.abs() > 1_000_000. || (size && mm <= 0.) {
                return Err("Invalid frame dimensions or coordinates".into());
            }
            replacements.push((range.clone(), format!("{mm}mm")));
        }
    }
    replacements.sort_by_key(|(r, _)| r.start);
    if replacements
        .windows(2)
        .any(|pair| pair[0].0.end > pair[1].0.start)
    {
        return Err("Duplicate property edit".into());
    }
    let mut result = source.to_owned();
    for (range, value) in replacements.into_iter().rev() {
        result.replace_range(range, &value);
    }
    Ok(result)
}
