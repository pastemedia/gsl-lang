//! Index literal coordinates in the original document, before expansion.
//! Use token byte ranges so comments and formatting survive a drag.
use gsl_syntax::{length_mm, tokenize_with_offsets, TokenKind as K};
use std::{collections::HashMap, ops::Range};

const PAINT_KEYS: [&str; 3] = ["fill", "opacity", "rotate"];
const SHAPE_KEYS: [&str; 3] = ["stroke", "stroke-width", "radius"];
const PUBLISHING_KEYS: [&str; 13] = [
    "index-list",
    "bibliography",
    "cite",
    "toc",
    "footnotes",
    "endnotes",
    "footnote",
    "endnote",
    "heading-level",
    "running-heading",
    "page-number",
    "page-ref",
    "title-ref",
];
const TYPE_KEYS: [&str; 8] = [
    "content",
    "href",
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
    pub field_at: Option<usize>,
    field_tokens: Vec<Range<usize>>,
    link_tokens: Vec<Range<usize>>,
    pub at: Option<Position>,
    pub size: Option<Position>,
}
pub(super) type Index = HashMap<String, Geometry>;

#[derive(Default)]
struct Block {
    page: Option<String>,
    id: Option<String>,
    geometry: Geometry,
    sizable: bool,
    managed: bool,
    children: Vec<(String, Geometry)>,
}

pub(super) struct SourceIndex {
    pub positions: Index,
    pub variants: Vec<String>,
    pub pages: HashMap<String, usize>,
}

pub(super) fn index(source: &str) -> Result<SourceIndex, String> {
    index_for(source, None)
}

pub(super) fn index_for(source: &str, master: Option<&str>) -> Result<SourceIndex, String> {
    let mut pages = HashMap::new();
    let (tokens, offsets) = tokenize_with_offsets(source)?;
    let mut stack = Vec::<Block>::new();
    let mut positions = Index::new();
    let mut document = false;
    let mut editing = false;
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
                    editing = match master {
                        Some(name) => named && kind == "@master" && tokens[i - 1].lexeme == name,
                        None => document,
                    };
                }
                if let Some(parent) = stack.last_mut() {
                    parent.geometry.field_at = None;
                }
                let page =
                    (master.is_none() && document && stack.len() == 1 && matches!(kind, "page" | "@page")).then(|| {
                        if named {
                            tokens[i - 1].lexeme.clone()
                        } else {
                            "page1".into()
                        }
                    });
                let page = if editing && stack.is_empty() {
                    master.map(str::to_owned)
                } else { page };
                let id = (editing
                    && named
                    && matches!(
                        kind,
                        "group"
                            | "rect"
                            | "circle"
                            | "ellipse"
                            | "table"
                            | "line"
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
                    if kind == "text" {
                        geometry.field_at = Some(start);
                    }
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
                    page,
                    geometry,
                    id,
                    sizable: matches!(
                        kind,
                        "rect" | "image" | "text" | "group" | "ellipse" | "barcode" | "table"
                    ),
                    ..Block::default()
                });
            }
            K::Colon if i > 0 => {
                let Some(block) = stack.last_mut() else {
                    continue;
                };
                let key = tokens[i - 1].lexeme.as_str();
                if matches!(key, "columns" | "next-frame") {
                    block.geometry.field_at = None;
                }
                if let Some(range) = block.geometry.typography.get_mut(key) {
                    let value = &tokens[i + 1];
                    if range.start == range.end
                        && tokens
                            .get(i + 2)
                            .is_some_and(|end| matches!(end.kind, K::Semicolon | K::RBrace))
                        && matches!(value.kind, K::Number | K::Ident | K::String | K::ColorHex)
                        && (!matches!(key, "content" | "footnote" | "endnote" | "cite" | "href")
                            || value.kind == K::String)
                    {
                        let width =
                            value.lexeme.len() + if value.kind == K::String { 2 } else { 0 };
                        *range = offsets[i + 1]..offsets[i + 1] + width;
                        if PUBLISHING_KEYS.contains(&key) || key == "href" {
                            // Remove only syntax tokens when switching fields. Comments stay in place.
                            let parts = if key == "href" {
                                &mut block.geometry.link_tokens
                            } else {
                                &mut block.geometry.field_tokens
                            };
                            parts.extend([
                                offsets[i - 1]..offsets[i - 1] + key.len(),
                                offsets[i]..offsets[i] + 1,
                                range.clone(),
                            ]);
                            if tokens[i + 2].kind == K::Semicolon {
                                parts.push(offsets[i + 2]..offsets[i + 2] + 1);
                            }
                            if parts
                                .windows(2)
                                .all(|pair| source[pair[0].end..pair[1].start].trim().is_empty())
                            {
                                let start = parts[0].start;
                                let end = parts.last().unwrap().end;
                                let space = source[..start].ends_with(' ');
                                parts.clear();
                                parts.push(start - usize::from(space)..end);
                            }
                        }
                    } else {
                        if PUBLISHING_KEYS.contains(&key) {
                            block.geometry.field_at = None;
                        }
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
                if let Some(page) = block.page {
                    pages.insert(page, offsets[i]);
                }
                block.geometry.typography.retain(|key, range| {
                    range.start != range.end
                        || (!PUBLISHING_KEYS.contains(key)
                            && (*key != "content" || block.geometry.field_at.is_some()))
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
    Ok(SourceIndex {
        positions,
        variants,
        pages,
    })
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
                    if PUBLISHING_KEYS.contains(&key)
                        && !matches!(key, "footnote" | "endnote" | "cite")
                    {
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
        "content" | "footnote" | "endnote" | "cite" if !raw.contains('"') => {
            Ok(format!(r#""{raw}""#))
        }
        "href"
            if !value.contains('"')
                && (value.starts_with('#') || gsl_syntax::valid_web_link(value)) =>
        {
            Ok(format!(r#""{value}""#))
        }
        "toc" | "footnotes" | "endnotes" | "bibliography" | "index-list" if value == "true" => {
            Ok("true".into())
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
        "text-align" if matches!(value, "left" | "center" | "right" | "start" | "end") => Ok(value.into()),
        _ => Err(format!("Invalid {key}")),
    }
}

pub(super) fn insert(
    source: &str,
    at: usize,
    op: &serde_json::Value,
) -> Result<(String, String), String> {
    let (prefix, paint) = match op["kind"].as_str() {
        Some("text") => ("text", r#"content: "";"#),
        Some("rect") => ("rect", "fill: #c6e4ea;"),
        _ => return Err("Expected text or rect".into()),
    };
    let number = |key: &str| {
        op[key]
            .as_f64()
            .filter(|v| v.is_finite() && *v > 0. && *v <= 1_000_000.)
            .ok_or("Invalid page dimensions")
    };
    let (w, h) = (number("width")?, number("height")?);
    let used: std::collections::HashSet<_> = source
        .split(|c: char| !c.is_alphanumeric() && c != '_' && c != '-')
        .collect();
    let id = (1..)
        .map(|i| format!("{prefix}_{i}"))
        .find(|name| !used.contains(name.as_str()))
        .unwrap();
    let line = source[..at].rsplit('\n').next().unwrap_or_default();
    let (indent, newline) = if line.trim().is_empty() {
        (line, "")
    } else {
        ("", "\n")
    };
    let mut edited = source.to_owned();
    edited.insert_str(at,&format!(
        "{newline}  {prefix} {id} {{ at: {:.4}mm {:.4}mm; size: {:.4}mm {:.4}mm; {paint} }}\n{indent}",
        w * 0.1, h * 0.4, w * 0.8, h * 0.2
    ));
    Ok((edited, id))
}

pub(super) fn apply(
    source: &str,
    positions: &Index,
    id: &str,
    ops: &[serde_json::Value],
) -> Result<String, String> {
    let geo = positions.get(id).ok_or("Expected an unmanaged frame")?;
    let mut replacements = Vec::new();
    if ops.is_empty() || ops.len() > 3 + geo.typography.len() {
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
        if key == "publishing" {
            let at = geo.field_at.ok_or("Select a plain text frame")?;
            let field = op["value"]["kind"]
                .as_str()
                .ok_or("Missing publishing field")?;
            if !field.is_empty() {
                if !PUBLISHING_KEYS.contains(&field) {
                    return Err("Unknown publishing field".into());
                }
                let value = type_literal(
                    field,
                    op["value"]["value"].as_str().ok_or("Missing field value")?,
                )?;
                replacements.push((at..at, format!(" {field}: {value};")));
            }
            for part in &geo.field_tokens {
                replacements.push((part.clone(), String::new()));
            }
            continue;
        }
        if let Some(range) = geo.typography.get(key) {
            if key == "href" && op["value"] == "" {
                for part in &geo.link_tokens {
                    replacements.push((part.clone(), String::new()));
                }
                continue;
            }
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
    replacements.sort_by_key(|(r, _)| (r.start, r.end));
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
