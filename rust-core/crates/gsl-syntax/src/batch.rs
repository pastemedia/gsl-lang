//! Expand templates and components once. Bind data as literals before layout.
use crate::{lowering, parse_document_inner, DocumentAst, NodeAst};
use std::collections::HashMap;

pub struct BatchTemplate {
    base: DocumentAst,
    composer: lowering::adaptive::Composer,
    defaults: HashMap<String, String>,
    seconds: f64,
}

impl BatchTemplate {
    pub fn parse(src: &str, variant: Option<&str>, seconds: f64) -> Result<Self, String> {
        let mut defaults = HashMap::new();
        let base = parse_document_inner(src, variant, seconds, Some(&mut defaults))?;
        if base.pages.is_empty() {
            return Err("Template has no pages".into());
        }
        Ok(Self {
            base,
            composer: Default::default(),
            defaults,
            seconds,
        })
    }

    pub fn record(
        &mut self,
        row: &HashMap<String, String>,
        number: usize,
    ) -> Result<DocumentAst, String> {
        let mut doc = self.base.clone();
        let number = number.to_string();
        let lookup = |key: &str| {
            if key == "record_number" {
                Some(number.as_str())
            } else {
                row.get(key)
                    .or_else(|| self.defaults.get(key))
                    .map(String::as_str)
            }
        };
        for page in &mut doc.pages {
            for layer in &mut page.layers {
                bind(&mut layer.nodes, &lookup)?;
            }
        }
        if doc.gsl_version == "0.8" {
            lowering::adaptive::lower_with_composer(&mut doc, self.seconds, &mut self.composer)?;
        }
        Ok(doc)
    }
}

fn bind<'a>(
    nodes: &mut [NodeAst],
    lookup: &impl Fn(&str) -> Option<&'a str>,
) -> Result<(), String> {
    for node in nodes {
        for prop in &mut node.props {
            let mut rest = prop.value.as_str();
            if !rest.contains("{{") {
                continue;
            }
            if !matches!(
                (node.kind.as_str(), prop.key.as_str()),
                ("text" | "span", "content")
                    | ("qrcode" | "barcode", "data" | "content")
                    | ("image", "src")
            ) {
                return Err(format!(
                    "Unsupported batch field on {}.{}",
                    node.id, prop.key
                ));
            }
            let mut result = String::new();
            while let Some((before, after)) = rest.split_once("{{") {
                let (key, tail) = after
                    .split_once("}}")
                    .ok_or_else(|| format!("Unclosed placeholder on {}", node.id))?;
                let key = key.trim();
                let value =
                    lookup(key).ok_or_else(|| format!("Missing field '{key}' on {}", node.id))?;
                if result.len() + before.len() + value.len() + tail.len() > 1024 * 1024 {
                    return Err(format!("Expanded field exceeds 1 MiB on {}", node.id));
                }
                result.push_str(before);
                result.push_str(value);
                rest = tail;
            }
            result.push_str(rest);
            prop.value = result;
        }
        bind(&mut node.children, lookup)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fields_are_literal_and_layout_runs_per_record() {
        let src = r#"@version 0.8; @var name "Default";
            document d {size:100mm 100mm; page p {
                text label {width:35mm; height:auto; content:"{{name}}";}
                qrcode code {size:25mm 25mm; data:"{{record_number}}/{{page_number}}/{{page_id}}";}
            }}"#;
        let mut template = BatchTemplate::parse(src, None, 0.).unwrap();
        let value = r#""Test"; } {{name}} calc(2mm + 3mm) sample sample sample""#;
        let a = template
            .record(&HashMap::from([("name".into(), value.into())]), 2)
            .unwrap();
        let b = template.record(&HashMap::new(), 3).unwrap();
        let first = &a.pages[0].layers[0].nodes;
        let second = &b.pages[0].layers[0].nodes;
        let get = |node: &NodeAst, key: &str| {
            node.props
                .iter()
                .find(|p| p.key == key)
                .unwrap()
                .value
                .clone()
        };
        assert_eq!(first.len(), 2);
        assert_eq!(crate::string_content(&get(&first[0], "content")), value);
        assert_eq!(get(&first[1], "data"), "\"2/1/p\"");
        assert_eq!(get(&second[0], "content"), "\"Default\"");
        assert_ne!(get(&first[0], "size"), get(&second[0], "size"));
    }
}
