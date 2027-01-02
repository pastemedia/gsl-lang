//! Lower legacy template instances and page masters before component and frame resolution.
use super::{count, prefix, Values};
use crate::{length_mm, DocumentAst, NodeAst, PageAst, Parser, Prop, TokenKind};
use std::collections::HashMap;

#[derive(Default)]
pub(crate) struct Legacy {
    masters: HashMap<String, PageAst>,
    templates: HashMap<String, NodeAst>,
    pub(crate) vars: Values,
    counts: HashMap<String, usize>,
}

fn get<'a>(props: &'a [Prop], name: &str) -> Option<&'a str> {
    props
        .iter()
        .find(|p| p.key == name)
        .map(|p| p.value.as_str())
}

fn interpolate(raw: &str, vars: &Values) -> String {
    let mut out = String::new();
    let mut rest = raw;
    while let Some((before, after)) = rest.split_once("{{") {
        let Some((key, tail)) = after.split_once("}}") else {
            break;
        };
        out.push_str(before);
        if let Some(s) = vars.get(key.trim()) {
            out.push_str(s);
        } else {
            out.push_str("{{");
            out.push_str(key);
            out.push_str("}}");
        }
        rest = tail;
    }
    out.push_str(rest);
    out
}

impl Legacy {
    pub(crate) fn parse(&mut self, p: &mut Parser) -> Result<(), String> {
        let duplicate = match p.peek().lexeme.as_str() {
            "@master" => {
                p.advance();
                let master = p.parse_page()?;
                self.masters.insert(master.id.clone(), master).is_some()
            }
            "@template" => {
                let template = p.parse_node()?;
                self.templates
                    .insert(template.id.clone(), template)
                    .is_some()
            }
            _ => {
                p.advance();
                let name = p.expect(TokenKind::Ident)?.lexeme;
                let value = p.parse_prop_value();
                self.vars
                    .insert(name, value.trim_matches('"').into())
                    .is_some()
            }
        };
        if duplicate {
            return Err("Duplicate master, template or variable".into());
        }
        Ok(())
    }

    pub(crate) fn apply(&mut self, doc: &mut DocumentAst) -> Result<(), String> {
        let mut budget = 50000usize;
        for (index, page) in doc.pages.iter_mut().enumerate() {
            let mut vars = self.vars.clone();
            vars.insert("page_id".into(), page.id.clone());
            vars.insert("page_number".into(), (index + 1).to_string());
            if let Some(key) = get(&page.props, "master") {
                let master = self
                    .masters
                    .get(key)
                    .ok_or_else(|| format!("Unknown master {key}"))?;
                for layer in &master.layers {
                    budget = budget
                        .checked_sub(count(&layer.nodes))
                        .ok_or("Master expansion limit")?;
                }
                let mut layers = master.layers.clone();
                for layer in &mut layers {
                    if layer.implicit {
                        layer.id = format!("master_{key}");
                        layer.implicit = false;
                    }
                }
                layers.append(&mut page.layers);
                page.layers = layers;
            }
            for layer in &mut page.layers {
                self.expand(&mut layer.nodes, &vars, &mut Vec::new(), &mut budget)?;
            }
        }
        Ok(())
    }

    // Styles have already matched authored IDs. Only repeated 0.8 masters
    // need instance names for document-wide frame maps and link targets.
    pub(crate) fn scope_masters(&self, doc: &mut DocumentAst) -> Result<(), String> {
        if doc.gsl_version != "0.8" || self.masters.is_empty() {
            return Ok(());
        }
        let mut counts = HashMap::new();
        for page in &doc.pages {
            if let Some(name) = get(&page.props, "master") {
                *counts.entry(name.to_owned()).or_insert(0usize) += 1;
            }
        }
        for page in &mut doc.pages {
            let Some(name) = get(&page.props, "master") else {
                continue;
            };
            if counts[name] < 2 {
                continue;
            }
            let len = self.masters.get(name).ok_or("Unknown master")?.layers.len();
            let mut names = std::collections::HashSet::new();
            let mut stack: Vec<_> = page.layers[..len].iter().flat_map(|l| &l.nodes).collect();
            while let Some(n) = stack.pop() {
                if !n.id.is_empty() {
                    names.insert(n.id.clone());
                }
                stack.extend(&n.children);
            }
            let mut local: Vec<_> = page.layers[len..].iter().flat_map(|l| &l.nodes).collect();
            while let Some(n) = local.pop() {
                if names.contains(&n.id) {
                    return Err(format!("Duplicate master and page object '{}'", n.id));
                }
                local.extend(&n.children);
            }
            for (i, layer) in page.layers.iter_mut().enumerate() {
                super::rewrite_references(&mut layer.nodes, &page.id, Some(&names))?;
                if i < len {
                    layer.id = format!("{}__{}", page.id, layer.id);
                    prefix(&mut layer.nodes, &page.id);
                }
            }
        }
        Ok(())
    }

    fn expand(
        &mut self,
        nodes: &mut [NodeAst],
        vars: &Values,
        stack: &mut Vec<String>,
        budget: &mut usize,
    ) -> Result<(), String> {
        for n in nodes {
            for p in &mut n.props {
                if p.value.contains("{{") {
                    p.value = interpolate(&p.value, vars);
                }
            }
            if n.kind != "use" {
                self.expand(&mut n.children, vars, stack, budget)?;
                continue;
            }
            let key = n.id.clone();
            if stack.contains(&key) || stack.len() >= 64 {
                return Err(format!("Recursive or deeply nested template {key}"));
            }
            let tpl = self
                .templates
                .get(&key)
                .ok_or_else(|| format!("Unknown template {key}"))?;
            *budget = budget
                .checked_sub(count(&tpl.children))
                .ok_or("Template expansion limit")?;
            let mut local = vars.clone();
            n.props.retain(|p| {
                if matches!(p.key.as_str(), "at" | "visible" | "opacity") {
                    return true;
                }
                local.insert(p.key.clone(), p.value.trim_matches('"').into());
                false
            });
            let number = self.counts.entry(key.clone()).or_default();
            *number += 1;
            n.id = format!("use_{key}_{number}");
            n.kind = "group".into();
            n.children = tpl.children.clone();
            stack.push(key);
            self.expand(&mut n.children, &local, stack, budget)?;
            stack.pop();
            prefix(&mut n.children, &n.id);
        }
        Ok(())
    }
}

fn size(n: &NodeAst) -> Result<(f64, f64), String> {
    let Some(pair) = get(&n.props, "size") else {
        return Ok((0., 0.));
    };
    let mut parts = pair.split_whitespace();
    Ok((
        length_mm(parts.next().ok_or("Missing width")?)?,
        length_mm(parts.next().ok_or("Missing height")?)?,
    ))
}

pub(crate) fn flow(n: &mut NodeAst) -> Result<(), String> {
    if n.kind != "group" {
        return Ok(());
    }
    let mode = get(&n.props, "flow").unwrap_or("none");
    if mode == "none" {
        return Ok(());
    }
    let gap = length_mm(get(&n.props, "gap").unwrap_or("0"))?;
    let pad = length_mm(get(&n.props, "padding").unwrap_or("0"))?;
    let cols = get(&n.props, "columns")
        .unwrap_or("2")
        .parse::<usize>()
        .ok()
        .filter(|x| (1..=24).contains(x))
        .ok_or("Invalid grid columns")?;
    let width = size(n)?.0;
    let cell = (width - 2. * pad - gap * (cols - 1) as f64) / cols as f64;
    let (mut x, mut y, mut row) = (pad, pad, 0.0_f64);
    for (index, child) in n.children.iter_mut().enumerate() {
        let (w, h) = size(child)?;
        if mode == "grid" {
            let col = index % cols;
            if index > 0 && col == 0 {
                y += row + gap;
                row = 0.;
            }
            let stride = if width > 0. { cell } else { w };
            if stride < 0. {
                return Err("Grid exceeds available width".into());
            }
            if w == 0. && width > 0. {
                child.props.retain(|p| p.key != "size");
                child.props.push(Prop {
                    key: "size".into(),
                    value: format!("{cell}mm {h}mm"),
                });
            }
            x = pad + col as f64 * (stride + gap);
            row = row.max(h);
        }
        child.props.retain(|p| p.key != "at");
        child.props.push(Prop {
            key: "at".into(),
            value: format!("{x}mm {y}mm"),
        });
        match mode {
            "vertical" => y += h + gap,
            "horizontal" => x += w + gap,
            "grid" => (),
            _ => return Err(format!("Unknown flow {mode}")),
        }
    }
    Ok(())
}
