//! Liang pattern matching. Keep the supplied dictionary and its notice together.
use std::{collections::HashMap, sync::OnceLock};

struct Patterns {
    scores: HashMap<String, Vec<u8>>,
    longest: usize,
}

fn english() -> &'static Patterns {
    static DATA: OnceLock<Patterns> = OnceLock::new();
    DATA.get_or_init(|| {
        let mut scores = HashMap::new();
        let mut longest = 0;
        for line in include_str!(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../../../gsl/resources/hyph_en_US.dic"
        ))
        .lines()
        .skip(5)
        {
            if !line.is_ascii() || line.is_empty() {
                continue;
            }
            let mut key = String::new();
            let mut points = vec![0];
            for b in line.bytes() {
                if b.is_ascii_digit() {
                    points[key.len()] = b - b'0';
                } else {
                    key.push(char::from(b));
                    points.push(0);
                }
            }
            longest = longest.max(key.len());
            scores.insert(key, points);
        }
        Patterns { scores, longest }
    })
}

pub(super) fn suggest(word: &str) -> String {
    let stem = word.trim_matches(|c: char| c.is_ascii_punctuation());
    if !(5..=128).contains(&stem.len()) || !stem.bytes().all(|b| b.is_ascii_alphabetic()) {
        return word.to_owned();
    }
    let dict = english();
    let padded = format!(".{}.", stem.to_ascii_lowercase());
    let mut scores = vec![0u8; padded.len() + 1];
    for i in 0..padded.len() {
        for end in i + 1..=padded.len().min(i + dict.longest) {
            if let Some(values) = dict.scores.get(&padded[i..end]) {
                for (out, &point) in scores[i..].iter_mut().zip(values) {
                    *out = (*out).max(point);
                }
            }
        }
    }
    let mut result = stem.to_owned();
    // Dictionary minima: leave two characters on the left and three on the right.
    for i in (2..=stem.len() - 3).rev() {
        if scores[i + 1] % 2 == 1 {
            result.insert(i, '\u{ad}');
        }
    }
    word.replacen(stem, &result, 1)
}

#[test]
fn dictionary_breaks() {
    assert_eq!(suggest("(hyphenation!)"), "(hy\u{ad}phen\u{ad}ation!)");
    assert_eq!(suggest("a1b2c3"), "a1b2c3");
    assert_eq!(suggest("hy\u{ad}phenation"), "hy\u{ad}phenation");
}
