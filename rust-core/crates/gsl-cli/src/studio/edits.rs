//! Index literal coordinates in the original document, before expansion.
//! Use token byte ranges so comments and formatting survive a drag.
use gsl_syntax::{length_mm, tokenize_with_offsets, TokenKind as K};
use std::{collections::HashMap, ops::Range};

type Position = [Range<usize>; 2];
pub(super) type Index = HashMap<String, Position>;

#[derive(Default)]
struct Block {
    id: Option<String>,
    position: Option<Position>,
    managed: bool,
    children: Vec<(String, Position)>,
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
                    ..Block::default()
                });
            }
            K::Colon if i > 0 => {
                let Some(block) = stack.last_mut() else {
                    continue;
                };
                match tokens[i - 1].lexeme.as_str() {
                    "layout" | "flow" | "combine" => block.managed = true,
                    "at" if block.id.is_some()
                        && i + 3 < tokens.len()
                        && matches!(tokens[i + 3].kind, K::Semicolon | K::RBrace)
                        && tokens[i + 1..=i + 2]
                            .iter()
                            .all(|t| t.kind == K::Number && length_mm(&t.lexeme).is_ok()) =>
                    {
                        block.position = Some(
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
                if let (Some(parent), Some(id), Some(pos)) =
                    (stack.last_mut(), block.id, block.position)
                {
                    parent.children.push((id, pos))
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
    value: &str,
) -> Result<String, String> {
    let ranges = positions
        .get(id)
        .ok_or("Only explicit, unmanaged positions can be dragged")?;
    let coords: Vec<_> = value.split_whitespace().collect();
    if coords.len() != 2 {
        return Err("Expected two coordinates".into());
    }
    let mut result = source.to_owned();
    for (range, raw) in ranges.iter().zip(coords).rev() {
        let mm = length_mm(raw)?;
        if mm.abs() > 1_000_000. {
            return Err("Coordinate out of range".into());
        }
        result.replace_range(range.clone(), &format!("{mm}mm"));
    }
    Ok(result)
}
