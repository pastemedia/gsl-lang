//! Index literal coordinates in the original document, before expansion.
//! Use token byte ranges so comments and formatting survive a drag.
use gsl_syntax::{length_mm, tokenize_with_offsets, TokenKind as K};
use std::{collections::HashMap, ops::Range};

type Position = [Range<usize>; 2];
#[derive(Default)]
pub(super) struct Geometry {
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
                stack.push(Block {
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
                match tokens[i - 1].lexeme.as_str() {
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
                let block = stack.pop().ok_or("Unmatched closing brace")?;
                if !block.managed {
                    for (id, pos) in block.children {
                        if positions.insert(id.clone(), pos).is_some() {
                            return Err(format!("Ambiguous node {id}"));
                        }
                    }
                }
                if let (Some(parent), Some(id)) = (stack.last_mut(), block.id) {
                    if block.geometry.at.is_some() || block.geometry.size.is_some() {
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

pub(super) fn apply(
    source: &str,
    positions: &Index,
    id: &str,
    ops: &[serde_json::Value],
) -> Result<String, String> {
    let geo = positions.get(id).ok_or("Expected an unmanaged frame")?;
    let mut replacements = Vec::new();
    if ops.is_empty() || ops.len() > 2 {
        return Err("Expected one frame edit".into());
    }
    for op in ops {
        if op["node_id"] != id || op["op"] != "set-prop" {
            return Err("Edit one object at a time".into());
        }
        let size = op["property"] == "size";
        let ranges = match op["property"].as_str() {
            Some("at") => &geo.at,
            Some("size") => &geo.size,
            _ => return Err("Expected at or size".into()),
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
