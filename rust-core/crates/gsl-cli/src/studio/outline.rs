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

pub(super) fn outline(
    source: &str,
    page: &str,
    master: Option<&str>,
) -> Result<(Value, Value), String> {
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
    let mut sheets: Vec<Value> = vec![];
    let mut in_sheet = false;
    let mut masters = vec![];
    let mut document_at = None;
    let mut rules: Vec<Value> = vec![];
    let mut rule = None;
    let mut insertion = None;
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
                    if document {
                        document_at = Some(offsets[start]);
                    } else if kind == "master" && named {
                        masters.push(id);
                    }
                }
                // Rules are siblings of the document or its pages. Keep
                // their indices separate from page-local ancestry links.
                if i > 0
                    && !named
                    && matches!(tokens[i - 1].kind, K::Ident | K::ColorHex)
                    && ((stack.is_empty() && !document)
                        || (document && stack.len() == 1 && !matches!(kind, "page" | "output")))
                {
                    rule = Some(rules.len());
                    rules.push(json!({"selector":kind, "line":tokens[start].line,
                        "open":offsets[i]+1, "props":{}}));
                }
                let sheet = document && stack.len() == 1 && kind == "page";
                if sheet {
                    in_sheet = true;
                    sheets.push(json!({"id":id,"open":offsets[i]+1,"props":{}}));
                }
                let parent = stack.last().copied().flatten();
                if parent.is_some()
                    || (master.is_none() && sheet && id == page)
                    || (stack.is_empty() && kind == "master" && master == Some(id))
                {
                    stack.push(Some(blocks.len()));
                    blocks.push(json!({"kind":kind,"id":id,"parent":parent,"start":offsets[start],"name":offsets[i-1],"nameEnd":end(i-1),"open":offsets[i]+1,"props":{}}));
                } else {
                    stack.push(None);
                }
            }
            K::RBrace => {
                if document && stack.len() == 2 {
                    in_sheet = false;
                }
                if document && stack.len() == 1 {
                    insertion = Some(offsets[i]);
                }
                rule = None;
                if let Some(Some(index)) = stack.pop() {
                    blocks[index]["end"] = json!(offsets[i] + 1);
                }
            }
            K::Colon if i > 0 => {
                let target = match (rule, stack.last()) {
                    (Some(index), _) => Some(&mut rules[index]),
                    (_, Some(Some(index))) => Some(&mut blocks[*index]),
                    _ => None,
                };
                let key = &tokens[i - 1].lexeme;
                if in_sheet && stack.len() == 2 && key == "master" {
                    let sheet = sheets.last_mut().unwrap();
                    if !sheet["master"].is_null()
                        || !tokens.get(i + 1).is_some_and(|v| v.kind == K::Ident)
                        || !tokens
                            .get(i + 2)
                            .is_some_and(|v| matches!(v.kind, K::Semicolon | K::RBrace))
                    {
                        sheet["ambiguous"] = json!(true);
                    } else {
                        sheet["master"] = json!(tokens[i + 1].lexeme);
                        sheet["props"]["master"] = json!([
                            offsets[i - 1],
                            offsets[i + 1],
                            end(i + 1),
                            offsets[i + 2] + usize::from(tokens[i + 2].kind == K::Semicolon)
                        ]);
                    }
                }
                if let Some(target) = target {
                    let j = i
                        + 1
                        + tokens[i + 1..]
                            .iter()
                            .take_while(|v| !matches!(v.kind, K::Semicolon | K::RBrace | K::Eof))
                            .count();
                    if j > i + 1 && j < tokens.len() {
                        if key == "d" && target["kind"] == "path" {
                            let data = &tokens[i + 1];
                            target["segments"] = if j == i + 2 && data.kind == K::String {
                                json!(editable_path(&data.lexeme))
                            } else {
                                Value::Null
                            };
                        }
                        if !target["props"][key].is_null() {
                            target["duplicates"][key] = json!(true);
                        }
                        target["props"][key] = json!([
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
    Ok((
        Value::Array(blocks),
        json!({"rules":rules,"insert":insertion,"masters":masters,"sheets":sheets,"documentAt":document_at}),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn style_ranges_preserve_source_order_and_page_indices() {
        let src = r#"@version 0.8;
// 🌊
text {fill:#112233;}
.title {font-size:12pt;}
#book {fill:#aaccee;}
document d {
  .title {font-size:14pt; fill:#ffffff;fill:#112233;}
  page p {text book {class:title;content:"海";}}
}"#;
        let (blocks, styles) = outline(src, "p", None).unwrap();
        assert_eq!(blocks[1]["parent"], 0);
        let rules = styles["rules"].as_array().unwrap();
        assert_eq!(rules.len(), 4);
        assert_eq!(rules[0]["selector"], "text");
        assert_eq!(rules[1]["line"], 4);
        assert_eq!(rules[2]["selector"], "#book");
        assert_eq!(rules[3]["selector"], ".title");
        assert_eq!(rules[3]["duplicates"]["fill"], true);
        let units: Vec<_> = src.encode_utf16().collect();
        let at = |v: &Value| v.as_u64().unwrap() as usize;
        let size = &rules[3]["props"]["font-size"];
        assert_eq!(
            String::from_utf16(&units[at(&size[1])..at(&size[2])]).unwrap(),
            "14pt"
        );
        assert_eq!(at(&styles["insert"]), units.len() - 1);
    }

    #[test]
    fn editable_curves() {
        let src = r#"document d {page p {path curve {d:"m1 2 h4 v5 q2 2 4 0 t4 0 z M5 6 c0 1 2 3 4 5 s2 3 4 5";}}}"#;
        let (b, _) = outline(src, "p", None).unwrap();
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
        let (b, _) = outline(src, "b", None).unwrap();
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
