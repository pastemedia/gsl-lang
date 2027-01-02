//! Liang patterns operate on Unicode scalar positions, never UTF-8 byte offsets.
use std::{collections::HashMap, sync::OnceLock};

pub(super) struct Patterns {
    scores: HashMap<String, Vec<u8>>,
    longest: usize,
    right: usize,
}

macro_rules! patterns {
    ($id:literal,$right:literal) => {{
        static DATA: OnceLock<Patterns> = OnceLock::new();
        DATA.get_or_init(|| {
            Patterns::parse(
                include_str!(concat!(
                    env!("CARGO_MANIFEST_DIR"),
                    "/../../../gsl/resources/hyph_",
                    $id,
                    ".dic"
                )),
                $right,
            )
        })
    }};
}

pub(super) fn dictionary(tag: &str) -> Result<&'static Patterns, String> {
    let name = tag.to_ascii_lowercase();
    let mut parts = name.split('-');
    Ok(match parts.next().unwrap_or_default() {
        "en" if parts.next() == Some("gb") => patterns!("en_GB", 3),
        "en" => patterns!("en_US", 3),
        "es" => patterns!("es", 2),
        "fr" => patterns!("fr", 2),
        "it" => patterns!("it", 2),
        "hi" => patterns!("hi", 2),
        "bn" => patterns!("bn", 2),
        _ => return Err(format!("No automatic hyphenation dictionary for {tag}")),
    })
}

impl Patterns {
    fn parse(data: &str, right: usize) -> Self {
        let mut scores = HashMap::new();
        let mut longest = 0;
        for line in data.lines().skip(1).map(str::trim) {
            if line.is_empty()
                || line.starts_with(['%', '#'])
                || line.starts_with(|c: char| c.is_ascii_uppercase())
            {
                continue;
            }
            let mut key = String::new();
            let mut values = vec![0];
            for c in line.chars() {
                if c.is_ascii_digit() {
                    *values.last_mut().unwrap() = c as u8 - b'0';
                } else {
                    key.push(c);
                    values.push(0);
                }
            }
            longest = longest.max(values.len() - 1);
            if values.iter().any(|&n| n > 0) {
                scores.insert(key, values);
            }
        }
        Self {
            scores,
            longest,
            right,
        }
    }

    pub(super) fn suggest(&self, word: &str) -> String {
        let stem =
            word.trim_matches(|c: char| c.is_ascii_punctuation() || "«»“”‘’…。।".contains(c));
        let len = stem.chars().count();
        if !(2 + self.right..=128).contains(&len)
            || !stem
                .chars()
                .all(|c| c.is_alphabetic() || ('\u{0900}'..='\u{09ff}').contains(&c))
        {
            return word.to_owned();
        }
        let padded = format!(".{}.", stem.to_lowercase());
        let offsets: Vec<_> = padded
            .char_indices()
            .map(|(i, _)| i)
            .chain([padded.len()])
            .collect();
        if offsets.len() != len + 3 {
            return word.to_owned();
        }
        let mut points = vec![0; len + 3];
        for i in 0..len + 2 {
            for end in i + 1..=(len + 2).min(i + self.longest) {
                if let Some(values) = self.scores.get(&padded[offsets[i]..offsets[end]]) {
                    for (score, &point) in points[i..].iter_mut().zip(values) {
                        *score = (*score).max(point);
                    }
                }
            }
        }
        let mut result = String::new();
        for (i, c) in stem.chars().enumerate() {
            if i >= 2 && i + self.right <= len && points[i + 1] % 2 == 1 {
                result.push('\u{ad}');
            }
            result.push(c);
        }
        word.replacen(stem, &result, 1)
    }
}

/// Map each word to its first span, ignoring style changes inside the word.
/// Offsets refer to the clean UTF-8 story used by the shaping and bidi passes.
pub(super) fn inline_points(
    raw: &str,
    runs: &[(usize, Option<&Patterns>)],
) -> std::collections::BTreeSet<usize> {
    let mut points = std::collections::BTreeSet::new();
    if !raw.contains('\u{ad}') && runs.iter().all(|r| r.1.is_none()) {
        return points;
    }
    let (mut index, mut start, mut removed) = (0, 0, 0);
    for (end, c) in raw.char_indices().chain(std::iter::once((raw.len(), ' '))) {
        if !c.is_whitespace() {
            continue;
        }
        if start < end {
            while start >= runs[index].0 {
                index += 1;
            }
            let word = &raw[start..end];
            let suggested;
            let marked = match runs[index].1 {
                Some(dict) if !word.contains('\u{ad}') => {
                    suggested = dict.suggest(word);
                    &suggested
                }
                _ => word,
            };
            let mut pos = start - removed;
            for ch in marked.chars() {
                if ch == '\u{ad}' {
                    points.insert(pos);
                } else {
                    pos += ch.len_utf8();
                }
            }
            removed += word.matches('\u{ad}').count() * '\u{ad}'.len_utf8();
        }
        start = end + c.len_utf8();
    }
    points
}

#[test]
fn dictionary_breaks() {
    for (tag, word, expected) in [
        ("en", "(hyphenation!)", "(hy-phen-ation!)"),
        ("en-GB", "organisation", "or-gan-isa-tion"),
        ("fr-CA", "bibliothèque", "bi-blio-thèque"),
        ("es", "conservación", "con-ser-va-ción"),
        ("it", "pubblicazione", "pub-bli-ca-zio-ne"),
        ("hi-IN", "पुस्तकालय", "पु-स्त-का-लय"),
        ("bn", "বাংলাদেশ", "বাং-লা-দেশ"),
    ] {
        assert_eq!(
            dictionary(tag)
                .unwrap()
                .suggest(word)
                .replace('\u{ad}', "-"),
            expected
        );
    }
    let us = dictionary("en-US").unwrap();
    assert_eq!(us.suggest("a1b2c3"), "a1b2c3");
    assert_eq!(us.suggest("hy\u{ad}phenation"), "hy\u{ad}phenation");
    assert!(dictionary("zz").is_err());
}
