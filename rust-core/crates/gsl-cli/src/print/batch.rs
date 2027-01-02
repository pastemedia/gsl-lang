//! Multi-record jobs use the same preflight, profiles and PDF writer as a single document.
use super::{DocumentAst, Result, Value};
use gsl_syntax::{BatchTemplate, NodeAst};
use std::collections::{HashMap, HashSet};

type Row = HashMap<String, String>;

// The csv crate accepts unclosed quotes and trailing bytes after a quoted
// field. Reject both so a damaged row cannot silently consume later records.
fn validate_quotes(data: &str) -> Result<()> {
    enum State {
        Start,
        Bare,
        Quoted,
        Close,
    }
    use State::*;
    let mut state = Start;
    for (i, b) in data.bytes().enumerate() {
        state = match (state, b) {
            (Quoted, b'"') => Close,
            (Quoted, _) => Quoted,
            (_, b',' | b'\n' | b'\r') => Start,
            (Start | Close, b'"') => Quoted,
            (Bare, b'"') | (Close, _) => {
                return Err(format!("Invalid CSV quote at byte {}", i + 1).into())
            }
            _ => Bare,
        };
    }
    if matches!(state, Quoted) {
        return Err("Unclosed quoted CSV field".into());
    }
    Ok(())
}

fn select_records(
    data: &str,
    json: bool,
    first: usize,
    limit: Option<usize>,
) -> Result<(usize, Vec<Row>)> {
    if first == 0 || limit == Some(0) {
        return Err("Expected a valid one-based start record and positive limit".into());
    }
    let start = first - 1;
    let selected = |i: usize| i >= start && i - start < limit.unwrap_or(usize::MAX);
    let mut available = 0;
    let data = data.strip_prefix('\u{feff}').unwrap_or(data);
    let mut rows = Vec::new();
    if json {
        for (i, value) in serde_json::from_str::<Vec<Value>>(data)?
            .into_iter()
            .enumerate()
        {
            available += 1;
            let object = value
                .as_object()
                .ok_or_else(|| format!("Record {} must be an object", i + 1))?;
            let mut row = Row::new();
            for (key, value) in object {
                let field = match value {
                    Value::String(s) => s.clone(),
                    Value::Number(_) | Value::Bool(_) => value.to_string(),
                    Value::Null => String::new(),
                    _ => {
                        return Err(
                            format!("Record {} field '{key}' must be a scalar", i + 1).into()
                        )
                    }
                };
                row.insert(key.clone(), field);
            }
            if selected(i) {
                rows.push(row);
            }
        }
    } else {
        validate_quotes(data)?;
        let mut csv = csv::Reader::from_reader(data.as_bytes());
        let headers = csv.headers()?.clone();
        let mut seen = HashSet::new();
        for name in &headers {
            if name.trim().is_empty() || !seen.insert(name.trim()) {
                return Err(format!("Blank or duplicate CSV header '{name}'").into());
            }
        }
        for (i, record) in csv.records().enumerate() {
            let record = record.map_err(|err| format!("Record {}: {err}", i + 1))?;
            available += 1;
            if !selected(i) {
                continue;
            }
            rows.push(
                headers
                    .iter()
                    .zip(record.iter())
                    .map(|(key, value)| (key.trim().into(), value.into()))
                    .collect(),
            );
        }
    }
    if available == 0 {
        return Err("Batch dataset contains zero records".into());
    }
    if rows.is_empty() {
        return Err(format!("Start record {first} exceeds {available} available records").into());
    }
    Ok((available, rows))
}

pub(super) struct Batch {
    pub document: DocumentAst,
    pub records: usize,
    pub available: usize,
    pub first: usize,
}

fn identify(nodes: &mut [NodeAst], number: usize) {
    for n in nodes {
        if !n.id.is_empty() {
            n.id = format!("rec{number}__{}", n.id);
        }
        identify(&mut n.children, number);
    }
}

impl Batch {
    pub fn run(&self) -> super::impose::Run {
        super::impose::Run {
            first: self.first,
            count: self.records,
        }
    }

    pub fn from_payload(
        src: &str,
        variant: Option<&str>,
        seconds: f64,
        input: &Value,
        preview: bool,
    ) -> Result<Self> {
        let data = input["data"].as_str().ok_or("Expected batch data")?;
        let json = match input["format"].as_str() {
            Some("csv") => false,
            Some("json") => true,
            _ => return Err("Expected csv or json".into()),
        };
        let number = |key: &str| -> Result<Option<usize>> {
            input
                .get(key)
                .map(|v| {
                    v.as_u64()
                        .map(|n| n as usize)
                        .ok_or_else(|| format!("Invalid {key}").into())
                })
                .transpose()
        };
        Self::compile(
            src,
            variant,
            seconds,
            data,
            json,
            number("start")?.unwrap_or(1),
            if preview { Some(1) } else { number("limit")? },
        )
    }

    pub fn compile(
        src: &str,
        variant: Option<&str>,
        seconds: f64,
        data: &str,
        json: bool,
        first: usize,
        limit: Option<usize>,
    ) -> Result<Self> {
        let (available, rows) = select_records(data, json, first, limit)?;
        let mut template = BatchTemplate::parse(src, variant, seconds)?;
        let records = rows.len();
        let mut combined: Option<DocumentAst> = None;
        for (i, row) in rows.iter().enumerate() {
            let number = first + i;
            let mut doc = template
                .record(row, number)
                .map_err(|err| format!("Record {number}: {err}"))?;
            for page in &mut doc.pages {
                page.id = format!("{}_rec{number}", page.id);
                for layer in &mut page.layers {
                    if !layer.implicit {
                        layer.id = format!("rec{number}__{}", layer.id);
                    }
                    identify(&mut layer.nodes, number);
                }
            }
            if let Some(job) = &mut combined {
                job.pages.append(&mut doc.pages)
            } else {
                combined = Some(doc);
            }
        }
        Ok(Self {
            document: combined.ok_or("No batch pages")?,
            records,
            available,
            first,
        })
    }

    pub fn report(&self) -> Value {
        serde_json::json!({"records":self.records,"available_records":self.available,
            "first_record":self.first,"pages":self.document.pages.len(),
            "page_ids":self.document.pages.iter().map(|p|&p.id).collect::<Vec<_>>()})
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn records(data: &str, json: bool) -> Result<Vec<Row>> {
        Ok(select_records(data, json, 1, None)?.1)
    }

    #[test]
    fn range_still_validates_unselected_rows() {
        let (count, rows) = select_records("id\n1\n2\n3", false, 2, Some(1)).unwrap();
        assert_eq!((count, rows.len(), rows[0]["id"].as_str()), (3, 1, "2"));
        assert!(select_records("id\n1\n2,3", false, 1, Some(1)).is_err());
    }

    #[test]
    fn csv_quotes_unicode_and_line_breaks() {
        let rows = records(
            "\u{feff}name,note\r\n\"J. \"\"Jane\"\", Jr.\",\"東京\nParis\"\r\n",
            false,
        )
        .unwrap();
        assert_eq!(rows[0]["name"], "J. \"Jane\", Jr.");
        assert_eq!(rows[0]["note"], "東京\nParis");
        for bad in [
            "a,a\n1,2",
            ",b\n1,2",
            "a,b\n1",
            "a\n\"one",
            "a\n\"one\"two",
            "a\n",
        ] {
            assert!(records(bad, false).is_err(), "{bad}");
        }
    }

    #[test]
    fn json_fields_are_scalar() {
        let rows = records(r#"[{"id":54,"ok":true,"note":null}]"#, true).unwrap();
        assert_eq!(rows[0]["id"], "54");
        assert_eq!(rows[0]["ok"], "true");
        assert_eq!(rows[0]["note"], "");
        for bad in ["[]", "{}", "[42]", r#"[{"a":[]}]"#] {
            assert!(records(bad, true).is_err());
        }
    }
}
