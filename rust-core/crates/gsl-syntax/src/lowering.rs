//! Resolve named values and expand reusable artwork before GIR and SVG diverge.
use super::{tokenize, DocumentAst, NodeAst, Parser, Prop, TokenKind};
use std::collections::{HashMap, HashSet};

type Values = HashMap<String, String>;

#[derive(Default)]
pub(super) struct Definitions {
    tokens: Values,
    namespaces: HashSet<String>,
    components: HashMap<String, (HashSet<String>, Vec<NodeAst>)>,
}

impl Definitions {
    pub(super) fn parse(&mut self, p: &mut Parser) -> Result<(), String> {
        let directive = p.advance().lexeme;
        let name = p.expect(TokenKind::Ident)?.lexeme;
        if directive == "@tokens" || directive == "@palette" {
            if !self.namespaces.insert(name.clone()) {
                return Err(format!("Duplicate namespace {name}"));
            }
            let block = p.node_body(directive, name.clone())?;
            if !block.children.is_empty() || block.props.is_empty() {
                return Err("Expected token declarations".into());
            }
            for prop in block.props {
                let key = format!("{name}.{}", prop.key);
                single(&prop.value)?;
                if self.tokens.insert(key.clone(), prop.value).is_some() {
                    return Err(format!("Duplicate token {key}"));
                }
            }
        } else {
            p.expect(TokenKind::LParen)?;
            let mut params = HashSet::new();
            while p.peek().kind != TokenKind::RParen {
                let param = p.expect(TokenKind::Ident)?.lexeme;
                if matches!(param.as_str(), "component" | "at") || !params.insert(param.clone()) {
                    return Err(format!("Invalid parameter {param}"));
                }
                if p.peek().kind == TokenKind::Comma {
                    p.advance();
                }
            }
            p.advance();
            let block = p.node_body(directive, name.clone())?;
            if block.children.is_empty() || !block.props.is_empty() {
                return Err("Components require graphic nodes".into());
            }
            if self
                .components
                .insert(name.clone(), (params, block.children))
                .is_some()
            {
                return Err(format!("Duplicate component {name}"));
            }
        }
        Ok(())
    }

    fn value(&self, raw: &str, args: &Values, stack: &mut Vec<String>) -> Result<String, String> {
        let mut remaining = 1_048_576usize;
        let mut parts = vec![];
        for token in tokenize(raw)? {
            let key = token.lexeme;
            let part = match token.kind {
                TokenKind::Eof => break,
                TokenKind::String => format!("\"{key}\""),
                TokenKind::Ident if args.contains_key(&key) => args[&key].clone(),
                TokenKind::Ident
                    if key
                        .split_once('.')
                        .is_some_and(|(ns, _)| self.namespaces.contains(ns)) =>
                {
                    if stack.len() >= 64 || stack.contains(&key) {
                        return Err(format!("Cyclic or deeply nested token {key}"));
                    }
                    let value = self
                        .tokens
                        .get(&key)
                        .ok_or_else(|| format!("Unknown token {key}"))?;
                    stack.push(key);
                    let result = self.value(value, &Values::new(), stack)?;
                    stack.pop();
                    result
                }
                _ => key,
            };
            remaining = remaining
                .checked_sub(part.len() + 1)
                .ok_or("Expanded value exceeds 1 MiB")?;
            parts.push(part);
        }
        Ok(parts.join(" "))
    }

    fn substitute(&self, props: &mut [Prop], args: &Values) -> Result<(), String> {
        if !self.tokens.is_empty() || !args.is_empty() {
            for prop in props {
                prop.value = self.value(&prop.value, args, &mut vec![])?;
            }
        }
        Ok(())
    }

    fn expand(
        &self,
        nodes: &mut [NodeAst],
        args: &Values,
        stack: &mut Vec<String>,
        budget: &mut usize,
    ) -> Result<(), String> {
        for node in nodes.iter_mut() {
            if node.kind != "instance" {
                self.substitute(&mut node.props, args)?;
                self.expand(&mut node.children, args, stack, budget)?;
                legacy::flow(node)?;
                continue;
            }
            if node.id.is_empty() || !node.children.is_empty() {
                return Err("Expected a named instance with arguments".into());
            }
            let mut fields = Values::new();
            for prop in node.props.drain(..) {
                if fields.insert(prop.key, prop.value).is_some() {
                    return Err("Duplicate instance argument".into());
                }
            }
            let key = fields.remove("component").ok_or("Missing component")?;
            let (params, template) = self
                .components
                .get(&key)
                .ok_or_else(|| format!("Unknown component {key}"))?;
            if let Some(at) = fields.remove("at") {
                node.props.push(Prop {
                    key: "at".into(),
                    value: self.value(&at, args, &mut vec![])?,
                });
            }
            if stack.len() >= 32
                || stack.contains(&key)
                || fields.len() != params.len()
                || !fields.keys().all(|k| params.contains(k))
            {
                return Err(format!(
                    "Recursive component or invalid arguments for {key}"
                ));
            }
            for value in fields.values_mut() {
                single(value)?;
                *value = self.value(value, args, &mut vec![])?;
            }
            *budget = budget
                .checked_sub(count(template))
                .ok_or("Component expansion limit exceeded")?;
            node.kind = "group".into();
            node.children = template.clone();
            stack.push(key);
            self.expand(&mut node.children, &fields, stack, budget)?;
            stack.pop();
            prefix(&mut node.children, &node.id);
        }
        frames::resolve(nodes)
    }

    pub(super) fn apply(&self, doc: &mut DocumentAst) -> Result<(), String> {
        let empty = Values::new();
        for key in self.tokens.keys() {
            self.value(key, &empty, &mut vec![])?;
        }
        self.substitute(&mut doc.props, &empty)?;
        for output in doc.outputs.iter_mut().chain(&mut doc.plates) {
            self.substitute(&mut output.props, &empty)?;
        }
        let mut budget = 50_000;
        for page in &mut doc.pages {
            self.substitute(&mut page.props, &empty)?;
            for layer in &mut page.layers {
                self.substitute(&mut layer.props, &empty)?;
                self.expand(&mut layer.nodes, &empty, &mut vec![], &mut budget)?;
            }
        }
        Ok(())
    }
}

fn single(raw: &str) -> Result<(), String> {
    let t = tokenize(raw)?;
    let mut depth = 0;
    for (i, v) in t.iter().enumerate() {
        match v.kind {
            TokenKind::Eof => break,
            TokenKind::LParen if i == 1 && t[0].kind == TokenKind::Ident || depth > 0 => depth += 1,
            TokenKind::RParen if depth > 0 => depth -= 1,
            _ if depth == 0 && i > 0 => return Err(format!("Expected a single value: {raw}")),
            _ => (),
        }
    }
    if raw.is_empty() || depth != 0 {
        return Err(format!("Invalid value: {raw}"));
    }
    Ok(())
}

fn count(nodes: &[NodeAst]) -> usize {
    nodes.iter().map(|n| 1 + count(&n.children)).sum()
}
fn prefix(nodes: &mut [NodeAst], id: &str) {
    for n in nodes {
        n.id = format!("{id}__{}", n.id);
        prefix(&mut n.children, id);
    }
}
mod frames;
pub(super) mod legacy;
