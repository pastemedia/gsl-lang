//! Multi-record jobs use the same preflight, profiles and PDF writer as a single document.
use super::{DocumentAst, Result, Value};
use gsl_syntax::{BatchTemplate, NodeAst};
use serde::de::{Deserializer, Error, SeqAccess, Visitor};
use std::collections::{HashMap, HashSet};
use std::io::{self, BufReader, Read};

type Row = HashMap<String, String>;

// The csv crate accepts unclosed quotes and trailing bytes after a quoted
// field. Reject both so a damaged row cannot silently consume later records.
struct CheckedCsv<R> {
    inner: R,
    state: State,
    offset: usize,
}
enum State {
    Start,
    Bare,
    Quoted,
    Close,
}
impl<R: Read> Read for CheckedCsv<R> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        use State::*;
        let len = self.inner.read(buf)?;
        if len == 0 && !buf.is_empty() && matches!(self.state, Quoted) {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "Unclosed quoted CSV field",
            ));
        }
        for &b in &buf[..len] {
            self.offset += 1;
            self.state = match (&self.state, b) {
                (Quoted, b'"') => Close,
                (Quoted, _) => Quoted,
                (_, b',' | b'\n' | b'\r') => Start,
                (Start | Close, b'"') => Quoted,
                (Bare, b'"') | (Close, _) => {
                    return Err(io::Error::new(
                        io::ErrorKind::InvalidData,
                        format!("Invalid CSV quote at byte {}", self.offset),
                    ))
                }
                _ => Bare,
            };
        }
        Ok(len)
    }
}

// A JSON array is one document. A stream of top-level values would
// accept a different file format and still allocate the entire array.
struct JsonRows<F>(F);

impl<'de, F: FnMut(usize, Value) -> Result<()>> Visitor<'de> for JsonRows<F> {
    type Value = usize;

    fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("an array of records")
    }

    fn visit_seq<A: SeqAccess<'de>>(mut self, mut seq: A) -> std::result::Result<usize, A::Error> {
        let mut count = 0;
        while let Some(value) = seq.next_element::<Value>()? {
            (self.0)(count, value).map_err(A::Error::custom)?;
            count += 1;
        }
        Ok(count)
    }
}

fn visit_records(
    mut input: impl Read,
    json: bool,
    first: usize,
    limit: Option<usize>,
    mut visit: impl FnMut(usize, &Row) -> Result<()>,
) -> Result<usize> {
    if first == 0 || limit == Some(0) {
        return Err("Expected a valid one-based start record and positive limit".into());
    }
    let start = first - 1;
    let selected = |i: usize| i >= start && i - start < limit.unwrap_or(usize::MAX);
    let mut available = 0;
    // Read up to three bytes even when the input arrives in short chunks.
    let mut prefix = Vec::new();
    input.by_ref().take(3).read_to_end(&mut prefix)?;
    if prefix == [0xef, 0xbb, 0xbf] {
        prefix.clear();
    }
    let input = prefix.as_slice().chain(input);
    if json {
        let mut decoder = serde_json::Deserializer::from_reader(BufReader::new(input));
        let rows = JsonRows(|i: usize, value: Value| -> Result<()> {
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
                visit(i + 1, &row)?;
            }
            Ok(())
        });
        available = decoder.deserialize_seq(rows)?;
        decoder.end()?;
    } else {
        let mut csv = csv::Reader::from_reader(CheckedCsv {
            inner: input,
            state: State::Start,
            offset: 0,
        });
        let headers = csv.headers()?.clone();
        let mut seen = HashSet::new();
        for name in &headers {
            if name.trim().is_empty() || !seen.insert(name.trim()) {
                return Err(format!("Blank or duplicate CSV header '{name}'").into());
            }
        }
        let mut record = csv::StringRecord::new();
        while csv
            .read_record(&mut record)
            .map_err(|err| format!("Record {}: {err}", available + 1))?
        {
            let i = available;
            available += 1;
            if !selected(i) {
                continue;
            }
            visit(
                i + 1,
                &headers
                    .iter()
                    .zip(record.iter())
                    .map(|(key, value)| (key.trim().into(), value.into()))
                    .collect(),
            )?;
        }
    }
    if available == 0 {
        return Err("Batch dataset contains zero records".into());
    }
    if start >= available {
        return Err(format!("Start record {first} exceeds {available} available records").into());
    }
    Ok(available)
}

pub(super) struct Batch {
    pub document: DocumentAst,
    uniform_pages: bool,
    pub records: usize,
    pub available: usize,
    pub first: usize,
}

fn identify(nodes: &mut [NodeAst], number: usize, offset: usize) {
    for n in nodes {
        if !n.id.is_empty() {
            n.id = format!("rec{number}__{}", n.id);
        }
        for prop in &mut n.props {
            if matches!(prop.key.as_str(), "@link-page" | "@link-pages") {
                prop.value = prop
                    .value
                    .split_whitespace()
                    .filter_map(|v| v.parse::<usize>().ok())
                    .map(|v| (v + offset).to_string())
                    .collect::<Vec<_>>()
                    .join(" ");
            }
        }
        identify(&mut n.children, number, offset);
    }
}

impl Batch {
    pub fn run(&self) -> Result<super::impose::Run> {
        if !self.uniform_pages {
            return Err("Imposition requires the same number of pages per record".into());
        }
        Ok(super::impose::Run {
            first: self.first,
            count: self.records,
        })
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
            data.as_bytes(),
            json,
            number("start")?.unwrap_or(1),
            if preview { Some(1) } else { number("limit")? },
        )
    }

    pub fn compile(
        src: &str,
        variant: Option<&str>,
        seconds: f64,
        data: impl Read,
        json: bool,
        first: usize,
        limit: Option<usize>,
    ) -> Result<Self> {
        let mut template = BatchTemplate::parse(src, variant, seconds)?;
        let mut result = None;
        let available = Self::chunks(
            &mut template,
            data,
            json,
            (first, limit),
            usize::MAX,
            |part| {
                result = Some(part);
                Ok(())
            },
        )?;
        let mut batch = result.ok_or("No batch pages")?;
        batch.available = available;
        Ok(batch)
    }

    pub fn chunks(
        template: &mut BatchTemplate,
        data: impl Read,
        json: bool,
        (first, limit): (usize, Option<usize>),
        size: usize,
        mut emit: impl FnMut(Self) -> Result<()>,
    ) -> Result<usize> {
        if size == 0 {
            return Err("Expected positive chunk size".into());
        }
        let mut combined: Option<Self> = None;
        let available = visit_records(data, json, first, limit, |number, row| {
            let mut doc = template
                .record(row, number)
                .map_err(|err| format!("Record {number}: {err}"))?;
            for page in &mut doc.pages {
                page.id = format!("{}_rec{number}", page.id);
                for layer in &mut page.layers {
                    if !layer.implicit {
                        layer.id = format!("rec{number}__{}", layer.id);
                    }
                    identify(
                        &mut layer.nodes,
                        number,
                        combined.as_ref().map_or(0, |b| b.document.pages.len()),
                    );
                }
            }
            if let Some(job) = &mut combined {
                job.uniform_pages &= job.document.pages.len() / job.records == doc.pages.len();
                job.document.pages.append(&mut doc.pages);
                job.records += 1;
            } else {
                combined = Some(Self {
                    document: doc,
                    first: number,
                    records: 1,
                    available: 0,
                    uniform_pages: true,
                });
            }
            if combined.as_ref().is_some_and(|job| job.records == size) {
                emit(combined.take().unwrap())?;
            }
            Ok(())
        })?;
        if let Some(last) = combined {
            emit(last)?;
        }
        Ok(available)
    }

    pub fn report(&self) -> Value {
        serde_json::json!({"records":self.records,"available_records":self.available,
            "first_record":self.first,"pages":self.document.pages.len(),
            "page_ids":self.document.pages.iter().map(|p|&p.id).collect::<Vec<_>>()})
    }
}

// A rendezvous channel keeps at most one chunk per worker plus the chunk
// being assembled. The producer assigns filenames before scheduling.
pub(super) fn render_parts(
    jobs: usize,
    produce: impl FnOnce(&mut dyn FnMut(usize, Batch) -> Result<()>) -> Result<usize>,
    render: impl Fn(usize, Batch) -> Result<()> + Sync,
) -> Result<usize> {
    if !(1..=64).contains(&jobs) {
        return Err("Expected --jobs between 1 and 64".into());
    }
    if jobs == 1 {
        return produce(&mut |i, part| render(i, part));
    }
    use std::sync::{mpsc, Arc, Mutex};
    let (tx, rx) = mpsc::sync_channel::<(usize, Batch)>(0);
    let queue = Arc::new(Mutex::new(rx));
    let error = Mutex::new(None);
    std::thread::scope(|scope| -> Result<usize> {
        for _ in 0..jobs {
            let queue = Arc::clone(&queue);
            let error = &error;
            let render = &render;
            let worker = move || loop {
                let task = queue.lock().unwrap().recv();
                let Ok((i, part)) = task else { break };
                if error.lock().unwrap().is_some() {
                    continue;
                }
                if let Err(e) = render(i, part) {
                    error
                        .lock()
                        .unwrap()
                        .get_or_insert_with(|| format!("Part {i}: {e}"));
                }
            };
            if let Err(e) = std::thread::Builder::new().spawn_scoped(scope, worker) {
                drop(tx);
                return Err(e.into());
            }
        }
        // Let the producer observe disconnects if no worker survives.
        drop(queue);
        let result = produce(&mut |i, part| {
            if let Some(message) = error.lock().unwrap().as_ref() {
                return Err(message.clone().into());
            }
            tx.send((i, part))
                .map_err(|_| "Batch renderer disconnected".into())
        });
        drop(tx);
        result
    })
    .and_then(|available| {
        if let Some(message) = error.into_inner().unwrap() {
            return Err(message.into());
        }
        Ok(available)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn select_records(
        data: &str,
        json: bool,
        first: usize,
        limit: Option<usize>,
    ) -> Result<(usize, Vec<Row>)> {
        let mut rows = Vec::new();
        let available = visit_records(data.as_bytes(), json, first, limit, |_, row| {
            rows.push(row.clone());
            Ok(())
        })?;
        Ok((available, rows))
    }

    #[test]
    fn unequal_page_counts_cannot_pair_different_records() {
        // One page plus three would look like two duplex pairs in the aggregate.
        let source = r#"@version 0.8; document job {page p {text t {size:80mm 6mm;paginate:true;content:"{{story}}";}}}"#;
        let data = br#"[{"story":"One"},{"story":"Two\nThree\nFour"}]"#;
        let batch = Batch::compile(source, None, 0., &data[..], true, 1, None).unwrap();
        assert_eq!(batch.document.pages.len(), 4);
        assert!(batch.run().is_err());
    }

    #[test]
    fn csv_validates_quotes_across_buffers() {
        let value = "x".repeat(8191);
        let csv = format!("id\n\"{value}\"\"end\"\n");
        assert_eq!(
            records(&csv, false).unwrap()[0]["id"],
            format!("{value}\"end")
        );
        assert!(select_records(&format!("id\n1\n\"{value}"), false, 1, Some(1)).is_err());
    }

    fn records(data: &str, json: bool) -> Result<Vec<Row>> {
        Ok(select_records(data, json, 1, None)?.1)
    }

    #[test]
    fn range_still_validates_unselected_rows() {
        let (count, rows) = select_records("id\n1\n2\n3", false, 2, Some(1)).unwrap();
        assert_eq!((count, rows.len(), rows[0]["id"].as_str()), (3, 1, "2"));
        assert!(select_records("id\n1\n2,3", false, 1, Some(1)).is_err());
        assert!(select_records(r#"[{},{"bad":[]}]"#, true, 1, Some(1)).is_err());
        assert!(select_records("[{}] [{}]", true, 1, Some(1)).is_err());
        let (count, rows) = select_records(r#"[{},{"id":2},{}]"#, true, 2, Some(1)).unwrap();
        assert_eq!((count, rows.len(), rows[0]["id"].as_str()), (3, 1, "2"));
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
