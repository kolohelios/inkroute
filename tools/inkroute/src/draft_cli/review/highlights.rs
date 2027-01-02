//! Display-only differences within a proposed pair. No reading is rewritten.
use std::ops::Range;

const MAX_WORDS: usize = 128;

#[cfg(test)]
mod oracle;
#[cfg(test)]
mod tests;

// Review cue only: retain leading zeroes, order, repetition and boundaries.
// Never interpret a string as a date, amount or identifier.
pub(super) fn numbers_differ(local: &str, cloud: &str) -> bool {
    fn runs(s: &str) -> Vec<&str> {
        let mut result = Vec::new();
        let mut start = None;
        let mut previous_numeric = false;
        let mut chars = s.char_indices().peekable();
        while let Some((offset, ch)) = chars.next() {
            let numeric = ch.is_numeric();
            let next_numeric = chars.peek().is_some_and(|(_, c)| c.is_numeric());
            let include = match ch {
                '$' | '£' | '€' | '¥' | '₹' => previous_numeric || next_numeric,
                ',' | '.' | '/' | ':' | '-' => previous_numeric && next_numeric,
                _ => numeric,
            };
            if include {
                start.get_or_insert(offset);
            } else if let Some(from) = start.take() {
                result.push(&s[from..offset]);
            }
            previous_numeric = numeric;
        }
        if let Some(from) = start {
            result.push(&s[from..]);
        }
        result
    }
    runs(local) != runs(cloud)
}

// Every maximum ordered alignment has one pair at each rank. A matching
// pair can occur in an optimum iff the optimal prefix and suffix around
// it, plus that pair, reach the optimum. Keep only ranks with one possible
// pair, so repeated words cannot force an arbitrary split.
fn anchors(left: &[&str], right: &[&str]) -> Vec<(usize, usize)> {
    let (n, m) = (left.len(), right.len());
    let mut prefix = vec![vec![0usize; m + 1]; n + 1];
    for (i, a) in left.iter().enumerate() {
        for (j, b) in right.iter().enumerate() {
            prefix[i + 1][j + 1] = if a == b {
                prefix[i][j] + 1
            } else {
                prefix[i][j + 1].max(prefix[i + 1][j])
            };
        }
    }
    let length = prefix[n][m];
    let mut positions = vec![None; length];
    let mut counts = vec![0; length];
    let mut suffix = vec![0; m + 1];
    for i in (0..n).rev() {
        let mut diagonal = 0;
        for j in (0..m).rev() {
            let old = suffix[j];
            if left[i] == right[j] {
                suffix[j] = diagonal + 1;
                let rank = prefix[i][j];
                if rank + suffix[j] == length {
                    counts[rank] += 1;
                    positions[rank] = Some((i, j));
                }
            } else {
                suffix[j] = old.max(suffix[j + 1]);
            }
            diagonal = old;
        }
    }
    positions
        .into_iter()
        .zip(counts)
        .filter_map(|(pair, n)| pair.filter(|_| n == 1))
        .collect()
}

fn words(input: &str) -> Vec<(usize, &str)> {
    let mut runs = Vec::new();
    let mut start = None;
    for (end, ch) in input.char_indices().chain([(input.len(), ' ')]) {
        if ch.is_alphanumeric() {
            start.get_or_insert(end);
        } else if let Some(offset) = start.take() {
            runs.push((offset, &input[offset..end]));
            if runs.len() > MAX_WORDS {
                break;
            }
        }
    }
    runs
}

#[derive(Default)]
pub(super) struct Highlights {
    pub local: Vec<Range<usize>>,
    pub cloud: Vec<Range<usize>>,
    pub coarse: bool,
}

impl Highlights {
    fn gap(&mut self, a: &str, b: &str, x: usize, y: usize) {
        if a == b {
            return;
        }
        let (prefix, suffix) = super::shared_edges(a, b);
        if prefix + suffix < a.len() {
            self.local.push(x + prefix..x + a.len() - suffix);
        }
        if prefix + suffix < b.len() {
            self.cloud.push(y + prefix..y + b.len() - suffix);
        }
    }
}

pub(super) fn compare(local: &str, cloud: &str) -> Highlights {
    let (a, b) = (words(local), words(cloud));
    let mut result = Highlights::default();
    let (mut x, mut y) = (0, 0);
    if a.len() > MAX_WORDS || b.len() > MAX_WORDS {
        result.coarse = true;
    } else {
        let left: Vec<_> = a.iter().map(|&(_, word)| word).collect();
        let right: Vec<_> = b.iter().map(|&(_, word)| word).collect();
        for (i, j) in anchors(&left, &right) {
            result.gap(&local[x..a[i].0], &cloud[y..b[j].0], x, y);
            x = a[i].0 + a[i].1.len();
            y = b[j].0 + b[j].1.len();
        }
    }
    result.gap(&local[x..], &cloud[y..], x, y);
    result
}
