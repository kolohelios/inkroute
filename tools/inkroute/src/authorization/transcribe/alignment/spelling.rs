//! Second-pass spelling proposals. Never reopen a word match, tie or inversion.
use super::{Best, Line};

const MAX_CELLS: usize = 32 * 1024 * 1024;

struct Key {
    chars: Vec<char>,
    eligible: bool,
}

fn keys(lines: &[Line<'_>], words: &[Best]) -> Vec<Key> {
    lines
        .iter()
        .zip(words)
        .map(|(line, best)| {
            // Ignore word boundaries (OCR often joins words). Short lines and
            // already matched lines still compete as possible alternative readings.
            let chars: Vec<_> = line.words.iter().flat_map(|s| s.chars()).collect();
            let eligible = best.total == 0
                && line.words.len() >= 2
                && chars.iter().filter(|c| c.is_alphabetic()).count() >= 18;
            Key { chars, eligible }
        })
        .collect()
}

fn distance(a: &[char], b: &[char], row: &mut Vec<usize>) -> usize {
    row.clear();
    row.extend(0..=b.len());
    for (i, x) in a.iter().enumerate() {
        let mut diagonal = row[0];
        row[0] = i + 1;
        for (j, y) in b.iter().enumerate() {
            let old = row[j + 1];
            row[j + 1] = (diagonal + usize::from(x != y)).min(1 + old.min(row[j]));
            diagonal = old;
        }
    }
    row[b.len()]
}

// Normalize by the longer line. Keep exact fractions so rounding cannot
// turn a near tie into a match. The page byte limit bounds the products.
#[derive(Clone, Copy)]
struct Error {
    edits: u64,
    length: u64,
}

impl Error {
    fn better(self, other: Self) -> bool {
        self.edits * other.length < other.edits * self.length
    }
}

#[derive(Default)]
struct Nearest {
    first: Option<(usize, Error)>,
    second: Option<Error>,
}

impl Nearest {
    fn consider(&mut self, index: usize, error: Error) {
        if self.first.is_none_or(|(_, old)| error.better(old)) {
            self.second = self.first.map(|(_, old)| old);
            self.first = Some((index, error));
        } else if self.second.is_none_or(|old| error.better(old)) {
            self.second = Some(error);
        }
    }

    fn unique(&self) -> Option<usize> {
        let (index, best) = self.first?;
        if 10 * best.edits > 3 * best.length {
            return None;
        }
        if let Some(next) = self.second {
            // At least ten percentage points of separation in both directions.
            if 10 * next.edits * best.length < (10 * best.edits + best.length) * next.length {
                return None;
            }
        }
        Some(index)
    }
}

pub(super) fn propose(
    local: &[Line<'_>],
    cloud: &[Line<'_>],
    left: &[Best],
    right: &[Best],
) -> Option<Vec<Option<usize>>> {
    let a = keys(local, left);
    let b = keys(cloud, right);
    let mut forward: Vec<_> = a.iter().map(|_| Nearest::default()).collect();
    let mut reverse: Vec<_> = b.iter().map(|_| Nearest::default()).collect();
    let mut budget = MAX_CELLS;
    let mut row = Vec::new();
    for (i, x) in a.iter().enumerate() {
        for (j, y) in b.iter().enumerate() {
            if !x.eligible && !y.eligible {
                continue;
            }
            let (m, n) = (x.chars.len(), y.chars.len());
            let length = m.max(n);
            // A distance >= 40% cannot win or veto any acceptable match.
            if 10 * m.abs_diff(n) >= 4 * length {
                continue;
            }
            budget = budget.checked_sub(m.checked_mul(n)?)?;
            let edits = distance(&x.chars, &y.chars, &mut row);
            let error = Error {
                edits: edits as u64,
                length: length as u64,
            };
            forward[i].consider(j, error);
            reverse[j].consider(i, error);
        }
    }
    Some(
        forward
            .iter()
            .enumerate()
            .map(|(i, best)| {
                best.unique()
                    .filter(|&j| a[i].eligible && b[j].eligible && reverse[j].unique() == Some(i))
            })
            .collect(),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rational_threshold_and_runner_up_are_inclusive_and_order_independent() {
        for (first, next, expected) in [
            (30, 40, true),
            (30, 39, false),
            (31, 50, false),
            (0, 0, false),
        ] {
            for order in [[0, 1], [1, 0]] {
                let mut best = Nearest::default();
                for i in order {
                    let (edits, length) = [(first, 100), (next * 2, 200)][i];
                    best.consider(i, Error { edits, length });
                }
                assert_eq!(best.unique(), expected.then_some(0));
            }
        }
    }

    #[test]
    fn edit_distance_counts_unicode_scalars_and_resets_the_row() {
        let mut row = Vec::new();
        for (a, b, expected) in [
            ("sitting", "kitten", 3),
            ("éa", "a", 1),
            ("", "文", 1),
            ("文", "文", 0),
        ] {
            let chars = |s: &str| s.chars().collect::<Vec<_>>();
            assert_eq!(distance(&chars(a), &chars(b), &mut row), expected);
        }
    }
}
