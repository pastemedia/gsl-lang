//! Source locations for structural edits. JavaScript indexes strings in UTF-16.
use gsl_syntax::{tokenize_with_offsets, TokenKind as K};
use serde_json::{json, Value};

// Expand relative, repeated and smooth commands for independent node edits.
// Leave arcs in the source editor rather than approximating them with cubics.
fn editable_path(data: &str) -> Option<Vec<Value>> {
    use svgtypes::{SimplePathSegment as S, SimplifyingPathParser};
    if data.contains(['a', 'A']) {
        return None;
    }
    let mut path = Vec::new();
    for segment in SimplifyingPathParser::from(data) {
        if path.len() >= 512 {
            return None;
        }
        let row = match segment.ok()? {
            S::MoveTo { x, y } => json!(["M", x, y]),
            S::LineTo { x, y } => json!(["L", x, y]),
            S::Quadratic { x1, y1, x, y } => json!(["Q", x1, y1, x, y]),
            S::CurveTo {
                x1,
                y1,
                x2,
                y2,
                x,
                y,
            } => json!(["C", x1, y1, x2, y2, x, y]),
            S::ClosePath => json!(["Z"]),
        };
        if row.as_array()?.iter().any(Value::is_null) {
            return None;
        }
        path.push(row);
    }
    (!path.is_empty()).then_some(path)
}

pub(super) fn blocks(source: &str, page: &str) -> Result<Value, String> {
    let (tokens, mut offsets) = tokenize_with_offsets(source)?;
    let (mut byte, mut units) = (0, 0);
    for pos in &mut offsets {
        units += source[byte..*pos].encode_utf16().count();
        byte = *pos;
        *pos = units;
    }
    let mut stack: Vec<Option<usize>> = vec![];
    let mut blocks: Vec<Value> = vec![];
    let mut document = false;
    let end = |i: usize| {
        offsets[i]
            + tokens[i].lexeme.encode_utf16().count()
            + if tokens[i].kind == K::String { 2 } else { 0 }
    };
    for (i, t) in tokens.iter().enumerate() {
        match t.kind {
            K::LBrace => {
                let named = i >= 2
                    && matches!(tokens[i - 1].kind, K::Ident | K::String)
                    && matches!(tokens[i - 2].kind, K::Ident | K::AtIdent);
                let start = i.saturating_sub(if named { 2 } else { 1 });
                let kind = tokens[start].lexeme.trim_start_matches('@');
                let id = if named {
                    tokens[i - 1].lexeme.as_str()
                } else if kind == "page" {
                    "page1"
                } else {
                    ""
                };
                if stack.is_empty() {
                    document = matches!(kind, "doc" | "document");
                }
                let parent = stack.last().copied().flatten();
                if parent.is_some()
                    || (document && stack.len() == 1 && kind == "page" && id == page)
                {
                    stack.push(Some(blocks.len()));
                    blocks.push(json!({"kind":kind,"id":id,"parent":parent,"start":offsets[start],"name":offsets[i-1],"nameEnd":end(i-1),"open":offsets[i]+1,"props":{}}));
                } else {
                    stack.push(None);
                }
            }
            K::RBrace => {
                if let Some(Some(index)) = stack.pop() {
                    blocks[index]["end"] = json!(offsets[i] + 1);
                }
            }
            K::Colon if i > 0 => {
                if let Some(Some(index)) = stack.last() {
                    let key = &tokens[i - 1].lexeme;
                    let j = i
                        + 1
                        + tokens[i + 1..]
                            .iter()
                            .take_while(|v| !matches!(v.kind, K::Semicolon | K::RBrace | K::Eof))
                            .count();
                    if j > i + 1 && j < tokens.len() {
                        if key == "d" && blocks[*index]["kind"] == "path" {
                            let data = &tokens[i + 1];
                            blocks[*index]["segments"] = if j == i + 2 && data.kind == K::String {
                                json!(editable_path(&data.lexeme))
                            } else {
                                Value::Null
                            };
                        }
                        blocks[*index]["props"][key] = json!([
                            offsets[i - 1],
                            offsets[i + 1],
                            end(j - 1),
                            offsets[j] + usize::from(tokens[j].kind == K::Semicolon)
                        ]);
                    }
                }
            }
            _ => (),
        }
    }
    Ok(Value::Array(blocks))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn editable_curves() {
        let src = r#"document d {page p {path curve {d:"m1 2 h4 v5 q2 2 4 0 t4 0 z M5 6 c0 1 2 3 4 5 s2 3 4 5";}}}"#;
        let b = blocks(src, "p").unwrap();
        assert_eq!(
            b[1]["segments"],
            json!([
                ["M", 1., 2.],
                ["L", 5., 2.],
                ["L", 5., 7.],
                ["Q", 7., 9., 9., 7.],
                ["Q", 11., 5., 13., 7.],
                ["Z"],
                ["M", 5., 6.],
                ["C", 5., 7., 7., 9., 9., 11.],
                ["C", 11., 13., 11., 14., 13., 16.]
            ])
        );
        assert!(editable_path("M0 0 A5 5 0 0 1 10 0").is_none());
        assert!(editable_path("M0 0 C2").is_none());
        assert!(editable_path(&"M0 0".repeat(513)).is_none());
    }

    #[test]
    fn utf16_ranges_and_nested_layers() {
        let src="document d {page a {text t {content:\"🌊\";}} page b {layer l {rect r {fill:#aabbcc;}}}}";
        let b = blocks(src, "b").unwrap();
        assert_eq!(b[2]["parent"], 1);
        let text: Vec<_> = src.encode_utf16().collect();
        let at = |v: &Value| v.as_u64().unwrap() as usize;
        let p = &b[2]["props"]["fill"];
        assert_eq!(
            String::from_utf16(&text[at(&p[1])..at(&p[2])]).unwrap(),
            "#aabbcc"
        );
    }
}
