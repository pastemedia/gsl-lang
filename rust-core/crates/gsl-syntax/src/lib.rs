//! GSL lexer and recursive-descent AST parser in Rust.
pub mod variations;

/// Unicode first strong character, ignoring isolated runs.
pub fn is_rtl(direction: &str, text: &str) -> bool {
    direction == "rtl"
        || (direction == "auto"
            && unicode_bidi::get_base_direction_full(text) == unicode_bidi::Direction::Rtl)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum TokenKind {
    Offset,
    Star,
    AtIdent,
    Ident,
    String,
    Number,
    ColorHex,
    LBrace,
    RBrace,
    LParen,
    RParen,
    Colon,
    Semicolon,
    Comma,
    Slash,
    Eof,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Token {
    pub kind: TokenKind,
    pub lexeme: String,
    pub line: usize,
    pub col: usize,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Prop {
    pub key: String,
    pub value: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NodeAst {
    pub kind: String,
    pub id: String,
    pub props: Vec<Prop>,
    pub children: Vec<NodeAst>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LayerAst {
    pub implicit: bool,
    pub id: String,
    pub is_plate: bool,
    pub props: Vec<Prop>,
    pub nodes: Vec<NodeAst>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PageAst {
    pub id: String,
    pub props: Vec<Prop>,
    pub layers: Vec<LayerAst>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DocumentAst {
    pub gsl_version: String,
    pub id: String,
    pub props: Vec<Prop>,
    pub pages: Vec<PageAst>,
    pub outputs: Vec<NodeAst>,
    pub plates: Vec<NodeAst>,
}

pub fn tokenize(src: &str) -> Result<Vec<Token>, String> {
    lex(src, None)
}

/// Tokenize with byte offsets for lossless source edits, including UTF-8 strings.
pub fn tokenize_with_offsets(src: &str) -> Result<(Vec<Token>, Vec<usize>), String> {
    let mut offsets = Vec::new();
    let tokens = lex(src, Some(&mut offsets))?;
    Ok((tokens, offsets))
}

fn lex(src: &str, mut offsets: Option<&mut Vec<usize>>) -> Result<Vec<Token>, String> {
    let bytes = src.as_bytes();
    let mut i = 0;
    let mut line = 1usize;
    let mut col = 1usize;
    let mut out = Vec::new();

    while i < bytes.len() {
        let ch = bytes[i] as char;
        if ch == ' ' || ch == '\t' || ch == '\r' {
            i += 1;
            col += 1;
            continue;
        }
        if ch == '\n' {
            i += 1;
            line += 1;
            col = 1;
            continue;
        }
        if ch == '/' && i + 1 < bytes.len() && bytes[i + 1] as char == '/' {
            while i < bytes.len() && bytes[i] as char != '\n' {
                i += 1;
            }
            continue;
        }
        if let Some(starts) = &mut offsets { starts.push(i); }
        let start_col = col;
        match ch {
            '{' => { out.push(Token { kind: TokenKind::LBrace, lexeme: "{".into(), line, col }); i += 1; col += 1; }
            '}' => { out.push(Token { kind: TokenKind::RBrace, lexeme: "}".into(), line, col }); i += 1; col += 1; }
            '(' => { out.push(Token { kind: TokenKind::LParen, lexeme: "(".into(), line, col }); i += 1; col += 1; }
            ')' => { out.push(Token { kind: TokenKind::RParen, lexeme: ")".into(), line, col }); i += 1; col += 1; }
            ':' => { out.push(Token { kind: TokenKind::Colon, lexeme: ":".into(), line, col }); i += 1; col += 1; }
            ';' => { out.push(Token { kind: TokenKind::Semicolon, lexeme: ";".into(), line, col }); i += 1; col += 1; }
            ',' => { out.push(Token { kind: TokenKind::Comma, lexeme: ",".into(), line, col }); i += 1; col += 1; }
            '*' => { out.push(Token { kind: TokenKind::Star, lexeme: "*".into(), line, col }); i += 1; col += 1; }
            '+' | '-' if bytes.get(i + 1).is_some_and(u8::is_ascii_whitespace) => {
                out.push(Token { kind: TokenKind::Offset, lexeme: ch.to_string(), line, col });
                i += 1;
                col += 1;
            }
            '/' => { out.push(Token { kind: TokenKind::Slash, lexeme: "/".into(), line, col }); i += 1; col += 1; }
            '"' => {
                i += 1;
                col += 1;
                let str_start = i;
                while i < bytes.len() && bytes[i] != b'"' {
                    i += 1;
                }
                if i >= bytes.len() {
                    return Err(format!("Unterminated string at {}:{}", line, start_col));
                }
                let s = src[str_start..i].to_string();
                col += s.chars().count() + 1;
                i += 1;
                out.push(Token { kind: TokenKind::String, lexeme: s, line, col: start_col });
            }
            '#' | '.' => {
                let start = i;
                i += 1;
                col += 1;
                while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || matches!(bytes[i], b'-' | b'_')) {
                    i += 1;
                    col += 1;
                }
                out.push(Token { kind: if ch == '#' { TokenKind::ColorHex } else { TokenKind::Ident }, lexeme: src[start..i].into(), line, col: start_col });
            }
            '@' => {
                let start = i;
                i += 1;
                col += 1;
                while i < bytes.len() && ((bytes[i] as char).is_ascii_alphanumeric() || bytes[i] as char == '-' || bytes[i] as char == '_') {
                    i += 1;
                    col += 1;
                }
                out.push(Token { kind: TokenKind::AtIdent, lexeme: src[start..i].into(), line, col: start_col });
            }
            c if c.is_ascii_digit() || (matches!(c, '-' | '+') && i + 1 < bytes.len() && (bytes[i + 1] as char).is_ascii_digit()) => {
                let start = i;
                i += 1;
                col += 1;
                while i < bytes.len() && ((bytes[i] as char).is_ascii_alphanumeric() || bytes[i] as char == '.' || bytes[i] as char == '%') {
                    i += 1;
                    col += 1;
                }
                out.push(Token { kind: TokenKind::Number, lexeme: src[start..i].into(), line, col: start_col });
            }
            c if c.is_ascii_alphabetic() || c == '_' => {
                let start = i;
                while i < bytes.len() && ((bytes[i] as char).is_ascii_alphanumeric() || matches!(bytes[i] as char, '-' | '_' | '.')) {
                    i += 1;
                    col += 1;
                }
                out.push(Token { kind: TokenKind::Ident, lexeme: src[start..i].into(), line, col: start_col });
            }
            other => return Err(format!("Unexpected character '{}' at {}:{}", other, line, col)),
        }
    }

    if let Some(starts) = offsets { starts.push(i); }
    out.push(Token { kind: TokenKind::Eof, lexeme: String::new(), line, col });
    Ok(out)
}

struct Parser {
    tokens: Vec<Token>,
    pos: usize,
}

impl Parser {
    fn peek(&self) -> &Token {
        &self.tokens[self.pos.min(self.tokens.len() - 1)]
    }

    fn advance(&mut self) -> Token {
        let tok = self.peek().clone();
        if self.pos < self.tokens.len() - 1 {
            self.pos += 1;
        }
        tok
    }

    fn expect(&mut self, kind: TokenKind) -> Result<Token, String> {
        let tok = self.peek().clone();
        if tok.kind == kind {
            Ok(self.advance())
        } else {
            Err(format!("Expected {:?}, got {:?} ('{}') at {}:{}", kind, tok.kind, tok.lexeme, tok.line, tok.col))
        }
    }

    fn parse_prop_value(&mut self) -> String {
        let mut parts = Vec::new();
        while !matches!(self.peek().kind, TokenKind::Semicolon | TokenKind::RBrace | TokenKind::Eof) {
            let t = self.advance();
            if t.kind == TokenKind::String {
                parts.push(format!("\"{}\"", t.lexeme));
            } else {
                parts.push(t.lexeme);
            }
        }
        if self.peek().kind == TokenKind::Semicolon {
            self.advance();
        }
        parts.join(" ")
    }

    fn parse_node(&mut self) -> Result<NodeAst, String> {
        let kind = self.advance().lexeme;
        let id = if matches!(self.peek().kind, TokenKind::Ident | TokenKind::String) {
            self.advance().lexeme
        } else {
            String::new()
        };
        self.node_body(kind, id)
    }

    fn node_body(&mut self, kind: String, id: String) -> Result<NodeAst, String> {
        self.expect(TokenKind::LBrace)?;
        let mut props = Vec::new();
        let mut children = Vec::new();
        while !matches!(self.peek().kind, TokenKind::RBrace | TokenKind::Eof) {
            let is_prop = self.pos + 1 < self.tokens.len() && self.tokens[self.pos + 1].kind == TokenKind::Colon;
            if is_prop {
                let key = self.advance().lexeme;
                self.expect(TokenKind::Colon)?;
                let value = self.parse_prop_value();
                props.push(Prop { key, value });
            } else {
                children.push(self.parse_node()?);
            }
        }
        self.expect(TokenKind::RBrace)?;
        Ok(NodeAst { kind, id, props, children })
    }

    fn parse_layer(&mut self, is_plate: bool) -> Result<LayerAst, String> {
        let id = if matches!(self.peek().kind, TokenKind::Ident | TokenKind::String) {
            self.advance().lexeme
        } else {
            "layer".into()
        };
        self.expect(TokenKind::LBrace)?;
        let mut props = Vec::new();
        let mut nodes = Vec::new();
        while !matches!(self.peek().kind, TokenKind::RBrace | TokenKind::Eof) {
            let is_prop = self.pos + 1 < self.tokens.len() && self.tokens[self.pos + 1].kind == TokenKind::Colon;
            if is_prop {
                let key = self.advance().lexeme;
                self.expect(TokenKind::Colon)?;
                let value = self.parse_prop_value();
                props.push(Prop { key, value });
            } else {
                nodes.push(self.parse_node()?);
            }
        }
        self.expect(TokenKind::RBrace)?;
        Ok(LayerAst { implicit: false, id, is_plate, props, nodes })
    }

    fn parse_page(&mut self) -> Result<PageAst, String> {
        let id = if matches!(self.peek().kind, TokenKind::Ident | TokenKind::String) {
            self.advance().lexeme
        } else {
            "page1".into()
        };
        self.expect(TokenKind::LBrace)?;
        let mut props = Vec::new();
        let mut layers = Vec::new();
        let mut implicit = Vec::new();
        while !matches!(self.peek().kind, TokenKind::RBrace | TokenKind::Eof) {
            if matches!(self.peek().lexeme.as_str(), "@layer" | "layer" | "@plate" | "plate") {
                let tag = self.advance().lexeme;
                let is_pl = tag == "@plate" || tag == "plate";
                layers.push(self.parse_layer(is_pl)?);
            } else if self.pos + 1 < self.tokens.len() && self.tokens[self.pos + 1].kind == TokenKind::Colon {
                let key = self.advance().lexeme;
                self.expect(TokenKind::Colon)?;
                let value = self.parse_prop_value();
                props.push(Prop { key, value });
            } else {
                let node = self.parse_node()?;
                implicit.push(node);
            }
        }
        self.expect(TokenKind::RBrace)?;
        if !implicit.is_empty() {
            layers.push(LayerAst {
                implicit: true,
                id: "default".into(),
                is_plate: false,
                props: vec![],
                nodes: implicit,
            });
        }
        Ok(PageAst { id, props, layers })
    }

    fn skip_block(&mut self) {
        while !matches!(self.peek().kind, TokenKind::LBrace | TokenKind::Semicolon | TokenKind::Eof) {
            self.advance();
        }
        if self.peek().kind == TokenKind::Semicolon {
            self.advance();
            return;
        }
        if self.peek().kind == TokenKind::LBrace {
            let mut depth = 0usize;
            while self.peek().kind != TokenKind::Eof {
                let t = self.advance();
                if t.kind == TokenKind::LBrace { depth += 1; }
                if t.kind == TokenKind::RBrace {
                    depth = depth.saturating_sub(1);
                    if depth == 0 { break; }
                }
            }
        }
    }
}

fn validate_ids(doc: &DocumentAst) -> Result<(), String> {
    use std::collections::HashSet;
    fn register<'a>(seen: &mut HashSet<&'a str>, id: &'a str) -> Result<(), String> {
        if !id.is_empty() && !seen.insert(id) {
            return Err(format!("Duplicate node ID '{id}'"));
        }
        Ok(())
    }

    let mut global = HashSet::new();
    let modern = matches!(doc.gsl_version.as_str(), "0.7" | "0.8");
    if modern {
        register(&mut global, &doc.id)?;
    }
    for page in &doc.pages {
        register(&mut global, &page.id)?;
        let mut local = HashSet::new();
        if page.layers.iter().any(|l| l.implicit) && page.layers.iter().any(|l| !l.implicit && l.id == "default") {
            return Err("Duplicate node ID 'default'".into());
        }
        let seen = if modern { &mut global } else { &mut local };
        for layer in &page.layers {
            if !layer.implicit {
                register(seen, &layer.id)?;
            }
            let mut stack: Vec<_> = layer.nodes.iter().collect();
            while let Some(node) = stack.pop() {
                if node.kind != "use" {
                    register(seen, &node.id)?;
                }
                if let Some(plate) = node.props.iter().find(|p| p.key == "plate") {
                    if !doc.plates.iter().any(|p| p.id == plate.value) {
                        return Err(format!("Unknown plate '{}'", plate.value));
                    }
                }
                stack.extend(&node.children);
            }
        }
    }
    Ok(())
}

mod lowering;

/// Convert a GSL physical length to millimetres for native layout and rendering.
pub fn length_mm(raw: &str) -> Result<f64, String> {
    if raw == "0" {
        return Ok(0.);
    }
    for (unit, scale) in [
        ("mm", 1.),
        ("cm", 10.),
        ("m", 1000.),
        ("ft", 304.8),
        ("in", 25.4),
        ("pt", 25.4 / 72.),
        ("px", 25.4 / 96.),
    ] {
        if let Some(num) = raw.strip_suffix(unit) {
            if let Ok(n) = num.parse::<f64>() {
                if (n * scale).is_finite() {
                    return Ok(n * scale);
                }
            }
        }
    }
    Err(format!("Expected length, got {raw}"))
}

/// Apply the same case mapping before text measurement and rendering.
pub fn transform_text(text:&str, transform:Option<&str>)->String {
    match transform {
        Some("uppercase") => text.to_uppercase(),
        Some("lowercase") => text.to_lowercase(),
        Some("capitalize") => {
            let mut start = true;
            let mut out = String::new();
            for c in text.chars() {
                if start {
                    out.extend(c.to_uppercase());
                } else {
                    out.extend(c.to_lowercase());
                }
                start = !c.is_alphabetic();
            }
            out
        }
        _ => text.to_owned(),
    }
}

pub fn parse_document(src: &str) -> Result<DocumentAst, String> {
    parse_document_with_options(src, None, 0.)
}

pub fn parse_document_with_options(
    src: &str,
    variant: Option<&str>,
    seconds: f64,
) -> Result<DocumentAst, String> {
    parse_document_inner(src, variant, seconds, None)
}

mod batch;
pub use batch::BatchTemplate;
pub use lowering::adaptive::expand_reader_tables;

/// Remove one GSL string delimiter pair, preserving quotes inside the value.
pub fn string_content(raw: &str) -> &str {
    raw.strip_prefix('"')
        .and_then(|v| v.strip_suffix('"'))
        .unwrap_or(raw)
}

fn parse_document_inner(
    src: &str,
    variant: Option<&str>,
    seconds: f64,
    defaults: Option<&mut std::collections::HashMap<String, String>>,
) -> Result<DocumentAst, String> {
    if !seconds.is_finite() || seconds < 0. {
        return Err("Expected a finite nonnegative time".into());
    }
    let mut variants = std::collections::HashMap::new();
    let tokens = tokenize(src)?;
    let mut version = None;
    let mut plates = Vec::new();
    let mut defs = lowering::Definitions::default();
    let mut legacy = lowering::legacy::Legacy::default();
    let mut p = Parser { tokens, pos: 0 };
    while p.peek().kind != TokenKind::Eof {
        if version.as_deref() == Some("0.8") && p.peek().lexeme != "document" && defs.rule(&mut p)? {
            continue;
        }
        if p.peek().lexeme == "@variant" {
            let v = p.parse_node()?;
            if v.id.is_empty() || variants.insert(v.id.clone(), v).is_some() {
                return Err("Missing or duplicate variant name".into());
            }
            continue;
        }
        if matches!(p.peek().lexeme.as_str(), "@master" | "@template" | "@var") {
            legacy.parse(&mut p)?;
            continue;
        }
        if p.peek().kind == TokenKind::AtIdent && p.peek().lexeme == "@plate" {
            let plate = p.parse_node()?;
            if plate.id.is_empty() || plates.iter().any(|other: &NodeAst| other.id == plate.id) {
                return Err(format!("Missing or duplicate plate name '{}'", plate.id));
            }
            plates.push(plate);
            continue;
        }
        if p.peek().kind == TokenKind::AtIdent && matches!(p.peek().lexeme.as_str(), "@component" | "@tokens" | "@palette") {
            defs.parse(&mut p)?;
            continue;
        }
        if p.peek().kind == TokenKind::AtIdent && p.peek().lexeme == "@version" {
            p.advance();
            let value = p.expect(TokenKind::Number)?.lexeme;
            p.expect(TokenKind::Semicolon)?;
            if !matches!(value.as_str(), "0.1" | "0.2" | "0.3" | "0.4" | "0.5" | "0.6" | "0.7" | "0.8") {
                return Err(format!("Unsupported GSL version '{value}'"));
            }
            if version.replace(value).is_some() {
                return Err("Duplicate @version directive".into());
            }
            continue;
        }
        if (p.peek().kind == TokenKind::AtIdent && p.peek().lexeme == "@doc") || (p.peek().kind == TokenKind::Ident && p.peek().lexeme == "document") {
            p.advance();
            let id = if matches!(p.peek().kind, TokenKind::Ident | TokenKind::String) {
                p.advance().lexeme
            } else {
                "document".into()
            };
            p.expect(TokenKind::LBrace)?;
            let mut props = Vec::new();
            let mut pages = Vec::new();
            let mut outputs = Vec::new();
            while !matches!(p.peek().kind, TokenKind::RBrace | TokenKind::Eof) {
                if version.as_deref() == Some("0.8") && !matches!(p.peek().lexeme.as_str(), "page" | "output") && defs.rule(&mut p)? {
                    continue;
                }
                if (p.peek().kind == TokenKind::AtIdent && p.peek().lexeme == "@page") || (p.peek().kind == TokenKind::Ident && p.peek().lexeme == "page") {
                    let _ = p.advance();
                    pages.push(p.parse_page()?);
                } else if p.peek().kind == TokenKind::Ident && p.peek().lexeme == "output" {
                    let output = p.parse_node()?;
                    if outputs.iter().any(|o: &NodeAst| o.id == output.id) {
                        return Err(format!("Duplicate output '{}'", output.id));
                    }
                    outputs.push(output);
                } else if p.pos + 1 < p.tokens.len() && p.tokens[p.pos + 1].kind == TokenKind::Colon {
                    let key = p.advance().lexeme;
                    p.expect(TokenKind::Colon)?;
                    let value = p.parse_prop_value();
                    props.push(Prop { key, value });
                } else {
                    p.advance();
                }
            }
            p.expect(TokenKind::RBrace)?;
            let mut doc = DocumentAst {
                gsl_version: version.unwrap_or_else(|| "0.2".into()),
                id, props, pages, outputs, plates,
            };
            defs.modern = doc.gsl_version == "0.8";
            if !defs.modern && (!variants.is_empty() || seconds != 0.) {
                return Err("Variants and time require GSL 0.8".into());
            }
            if let Some(name) = variant {
                let v = variants.remove(name).ok_or_else(|| format!("Unknown variant {name}"))?;
                lowering::adaptive::apply_variant(&mut doc, v)?;
            }
            let batch = defaults.is_some();
            if let Some(vars) = defaults {
                *vars = std::mem::take(&mut legacy.vars);
            }
            legacy.apply(&mut doc)?;
            defs.apply(&mut doc)?;
            legacy.scope_masters(&mut doc)?;
            validate_ids(&doc)?;
            if defs.modern && !batch {
                lowering::adaptive::lower(&mut doc, seconds)?;
            }
            return Ok(doc);
        } else {
            p.skip_block();
        }
    }
    Err("No @doc block found in GSL source".into())
}

/// Only web URLs may become external PDF actions, including from imported GIR.
pub fn valid_web_link(value: &str) -> bool {
    let Some(rest) = value.strip_prefix("https://").or_else(|| value.strip_prefix("http://")) else { return false };
    !rest.split(['/', '?', '#']).next().unwrap_or("").is_empty()
        && value.bytes().all(|b| b.is_ascii_graphic() && b != b'\\')
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn large_format_lengths() {
        assert!((length_mm("12ft").unwrap() - 3657.6).abs() < 1e-9);
        assert_eq!(length_mm("2.5m").unwrap(), 2500.);
        assert_eq!(length_mm("2.5cm").unwrap(), 25.);
        assert_eq!(length_mm("2.5mm").unwrap(), 2.5);
    }

    #[test]
    fn parse_basic_doc_and_page() {
        let src = r#"document poster { page p1 { size: 210mm 297mm; layer bg { rect card { at: 0mm 0mm; size: 90mm 55mm; } } } }"#;
        let doc = parse_document(src).expect("should parse");
        assert_eq!(doc.id, "poster");
        assert_eq!(doc.pages.len(), 1);
        assert_eq!(doc.pages[0].layers.len(), 1);
        assert_eq!(doc.pages[0].layers[0].nodes[0].id, "card");
    }

    #[test]
    fn parse_legacy_at_doc_alias() {
        let src = r#"@doc poster { @page p1 { @layer bg { rect card { at: 0mm 0mm; size: 90mm 55mm; } } } }"#;
        let doc = parse_document(src).expect("should parse legacy alias");
        assert_eq!(doc.id, "poster");
        assert_eq!(doc.pages[0].layers[0].nodes[0].id, "card");
    }
}
