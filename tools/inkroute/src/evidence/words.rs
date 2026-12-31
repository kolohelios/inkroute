use std::collections::BTreeMap;

use serde::Serialize;

const MAX_CANDIDATES: usize = 5;

#[derive(Debug, Serialize)]
pub struct Word {
    pub text: String,
    pub byte_start: usize,
    pub byte_end: usize,
    pub greedy_mass: f64,
    pub candidates: Vec<Candidate>,
    pub omitted_candidate_count: usize,
    pub omitted_mass: f64,
}

#[derive(Debug, Serialize)]
pub struct Candidate {
    pub text: String,
    pub mass: f64,
}

/// Summarize retained path mass by token index, without redistributing mass
/// from paths whose token count differs from the greedy line's.
pub(super) fn summarize(greedy: &str, paths: &[(String, f64)]) -> (Vec<Word>, f64) {
    let greedy_tokens: Vec<_> = greedy.split_whitespace().collect();
    let word_count = greedy_tokens.len();
    let mut masses = vec![BTreeMap::new(); word_count];
    let mut tokens = Vec::with_capacity(word_count);
    let mut incompatible_mass = 0.0;

    for (path, mass) in paths {
        tokens.clear();
        let mut path_tokens = path.split_whitespace();
        tokens.extend(path_tokens.by_ref().take(word_count));
        if tokens.len() != word_count || path_tokens.next().is_some() {
            incompatible_mass += *mass;
            continue;
        }
        for (position, &token) in masses.iter_mut().zip(&tokens) {
            *position.entry(token).or_insert(0.0) += *mass;
        }
    }

    let words = greedy_tokens
        .into_iter()
        .zip(masses)
        .map(|(text, masses)| summarize_word(greedy, text, masses))
        .collect();
    (words, incompatible_mass)
}

fn summarize_word(greedy: &str, text: &str, masses: BTreeMap<&str, f64>) -> Word {
    // `text` is a slice returned by `greedy.split_whitespace()`.
    let byte_start = text.as_ptr().addr() - greedy.as_ptr().addr();
    let greedy_mass = masses.get(text).map_or(0.0, |&mass| mass);
    let candidate_count = masses.len();
    let mut top: Vec<(&str, f64)> = Vec::with_capacity(candidate_count.min(MAX_CANDIDATES));
    let mut omitted_mass = 0.0;

    // Traverse tokens in lexical order so omitted mass sums deterministically.
    for (token, mass) in masses {
        let index = top.partition_point(|&(other, other_mass)| {
            mass.total_cmp(&other_mass)
                .then_with(|| other.cmp(token))
                .is_lt()
        });
        if index == MAX_CANDIDATES {
            omitted_mass += mass;
        } else {
            if top.len() == MAX_CANDIDATES {
                omitted_mass += top.pop().map_or(0.0, |(_, mass)| mass);
            }
            top.insert(index, (token, mass));
        }
    }

    Word {
        text: text.to_owned(),
        byte_start,
        byte_end: byte_start + text.len(),
        greedy_mass,
        omitted_candidate_count: candidate_count - top.len(),
        omitted_mass,
        candidates: top
            .into_iter()
            .map(|(token, mass)| Candidate {
                text: token.to_owned(),
                mass,
            })
            .collect(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn paths(entries: &[(&str, f64)]) -> Vec<(String, f64)> {
        entries
            .iter()
            .map(|&(text, mass)| (text.to_owned(), mass))
            .collect()
    }

    fn candidates(word: &Word) -> Vec<(&str, f64)> {
        word.candidates
            .iter()
            .map(|item| (item.text.as_str(), item.mass))
            .collect()
    }

    #[test]
    fn keeps_raw_tokens_and_greedy_utf8_byte_spans() {
        let greedy = " \t café\u{2003}犬!\n";
        let (words, incompatible) = summarize(
            greedy,
            &paths(&[
                ("café  犬!", 0.25),
                ("café\t犬!", 0.125),
                ("café, 犬", 0.125),
            ]),
        );

        assert_eq!(incompatible, 0.0);
        assert_eq!(words.len(), 2);
        assert_eq!((words[0].byte_start, words[0].byte_end), (3, 8));
        assert_eq!((words[1].byte_start, words[1].byte_end), (11, 15));
        for word in &words {
            assert_eq!(word.text, greedy[word.byte_start..word.byte_end]);
            assert_eq!(word.greedy_mass, 0.375);
            assert_eq!(word.omitted_candidate_count, 0);
            assert_eq!(word.omitted_mass, 0.0);
        }
        assert_eq!(candidates(&words[0]), [("café", 0.375), ("café,", 0.125)]);
        assert_eq!(candidates(&words[1]), [("犬!", 0.375), ("犬", 0.125)]);
    }

    #[test]
    fn aggregates_by_index_and_excludes_incompatible_paths_entirely() {
        let (words, incompatible) = summarize(
            "a b",
            &paths(&[("a b", 0.25), ("b a", 0.125), ("a", 0.25), ("a b c", 0.125)]),
        );

        assert_eq!(incompatible, 0.375);
        assert_eq!(candidates(&words[0]), [("a", 0.25), ("b", 0.125)]);
        assert_eq!(candidates(&words[1]), [("b", 0.25), ("a", 0.125)]);
    }

    #[test]
    fn breaks_ties_lexically_and_reports_truncated_mass_including_greedy() {
        let (words, incompatible) = summarize(
            "original",
            &paths(&[
                ("z", 0.25),
                ("e", 0.125),
                ("d", 0.125),
                ("c", 0.125),
                ("b", 0.125),
                ("a", 0.0625),
                ("a", 0.0625),
                ("original", 0.0625),
            ]),
        );

        assert_eq!(incompatible, 0.0);
        let word = &words[0];
        assert_eq!(word.text, "original");
        assert_eq!(word.greedy_mass, 0.0625);
        assert_eq!(word.omitted_candidate_count, 2);
        assert_eq!(word.omitted_mass, 0.1875);
        assert_eq!(
            candidates(word),
            [
                ("z", 0.25),
                ("a", 0.125),
                ("b", 0.125),
                ("c", 0.125),
                ("d", 0.125)
            ]
        );
    }

    #[test]
    fn handles_empty_lines_and_missing_paths() {
        let (words, incompatible) = summarize(" \t", &paths(&[("", 0.25), ("a", 0.125)]));
        assert!(words.is_empty());
        assert_eq!(incompatible, 0.125);

        let (words, incompatible) = summarize("a", &[]);
        assert_eq!(incompatible, 0.0);
        assert_eq!(words[0].text, "a");
        assert_eq!(words[0].greedy_mass, 0.0);
        assert!(words[0].candidates.is_empty());
        assert_eq!(words[0].omitted_candidate_count, 0);
        assert_eq!(words[0].omitted_mass, 0.0);
    }
}
