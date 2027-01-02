//! Propose line correspondences, never new readings or tighter coordinates.
use serde_json::{json, Value};

const POLICY: &str = "band-lines-v1";
const MAX_LINES: usize = 512;
const MAX_WORDS: usize = 2048;

struct Line<'a> {
    band: u64,
    number: usize,
    raw: &'a str,
    words: Vec<String>,
}

#[derive(Default)]
struct Page<'a> {
    lines: Vec<Line<'a>>,
    bytes: usize,
    words: usize,
}

impl<'a> Page<'a> {
    fn add(&mut self, band: u64, text: &'a str) -> Option<()> {
        self.bytes += text.len();
        if self.bytes > 65536 {
            return None;
        }
        for (i, raw) in text.lines().enumerate() {
            if raw.trim().is_empty() {
                continue;
            }
            // The prompt's uncertainty markers are not matching evidence.
            let words: Vec<_> = raw
                .to_lowercase()
                .replace("[unclear]", " ")
                .replace("[obscured]", " ")
                .split(|c: char| !c.is_alphanumeric())
                .filter(|w| !w.is_empty())
                .map(str::to_owned)
                .collect();
            self.words += words.len();
            if self.words > MAX_WORDS || self.lines.len() >= MAX_LINES {
                return None;
            }
            self.lines.push(Line {
                band,
                number: i + 1,
                raw,
                words,
            });
        }
        Some(())
    }
}

// Across every pair of lines this visits at most MAX_WORDS squared cells.
fn common(a: &[String], b: &[String], row: &mut Vec<usize>) -> usize {
    row.clear();
    row.resize(b.len() + 1, 0);
    for x in a {
        let mut diagonal = 0;
        for (j, y) in b.iter().enumerate() {
            let old = row[j + 1];
            row[j + 1] = if x == y {
                diagonal + 1
            } else {
                old.max(row[j])
            };
            diagonal = old;
        }
    }
    row[b.len()]
}

#[derive(Default)]
struct Best {
    index: Option<usize>,
    shared: usize,
    total: usize,
}

impl Best {
    fn consider(&mut self, index: usize, shared: usize, total: usize) {
        // Compare ordered overlap fractions exactly; never break ties by position.
        if self.total == 0 || shared * self.total > self.shared * total {
            *self = Self {
                index: Some(index),
                shared,
                total,
            };
        } else if shared * self.total == self.shared * total {
            self.index = None;
        }
    }
}

fn pairs(local: &[Line<'_>], cloud: &[Line<'_>]) -> Vec<Option<usize>> {
    let mut left: Vec<_> = local.iter().map(|_| Best::default()).collect();
    let mut right: Vec<_> = cloud.iter().map(|_| Best::default()).collect();
    let mut row = Vec::new();
    for (i, a) in local.iter().enumerate() {
        for (j, b) in cloud.iter().enumerate() {
            let total = a.words.len() + b.words.len();
            let shared = common(&a.words, &b.words, &mut row);
            if shared >= 2 && 3 * shared >= total {
                left[i].consider(j, shared, total);
                right[j].consider(i, shared, total);
            }
        }
    }
    let mutual: Vec<_> = left
        .iter()
        .enumerate()
        .map(|(i, best)| best.index.filter(|&j| right[j].index == Some(i)))
        .collect();
    // Withhold both sides of an order inversion, not just the later one.
    mutual
        .iter()
        .enumerate()
        .map(|(i, best)| {
            best.filter(|&j| {
                mutual[..i].iter().flatten().all(|&k| k < j)
                    && mutual[i + 1..].iter().flatten().all(|&k| k > j)
            })
        })
        .collect()
}

pub(super) fn align(items: &Value, reading: &str) -> Value {
    compare(items, reading).unwrap_or_else(|| json!({"policy": POLICY, "status":"limit"}))
}

fn compare(items: &Value, reading: &str) -> Option<Value> {
    let mut local = Page::default();
    let mut cloud = Page::default();
    cloud.add(0, reading)?;
    for item in items.as_array()? {
        if item["role"] == "band" && item["status"] == "candidate" {
            local.add(item["id"].as_u64()?, item["attempts"][0]["text"].as_str()?)?;
        }
    }
    let mut used = vec![false; cloud.lines.len()];
    let mut matches = pairs(&local.lines, &cloud.lines).into_iter();
    let mut bands = Vec::new();
    for group in local.lines.chunk_by(|a, b| a.band == b.band) {
        let mut lines = Vec::new();
        for line in group {
            let other = matches.next()?.map(|j| {
                used[j] = true;
                &cloud.lines[j]
            });
            let status = match other {
                Some(b) if b.raw == line.raw => "same",
                Some(_) => "different",
                None => "unplaced",
            };
            lines.push(json!({"local_line":line.number, "cloud_line":other.map(|b| b.number), "status":status}));
        }
        bands.push(json!({"item_id":group[0].band, "lines":lines}));
    }
    let unplaced: Vec<_> = cloud
        .lines
        .iter()
        .zip(used)
        .filter_map(|(b, used)| (!used).then_some(b.number))
        .collect();
    Some(json!({"policy":POLICY, "status":"ready", "bands":bands, "unplaced_cloud_lines":unplaced}))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn band(id: u64, text: &str) -> Value {
        json!({"id":id, "role":"band", "status":"candidate", "attempts":[{"text":text}]})
    }

    #[test]
    fn references_original_lines_and_only_draft_bands() {
        let local = json!([band(1,"A river\n\nÉcole 1814!"), {"role":"band","status":"failed"},
            {"role":"writing","status":"candidate"}, band(4,"North side road")]);
        let result = align(
            &local,
            "A river\r\nÉCOLE 1814\n\nOther line\nNorth west road",
        );
        assert_eq!(
            result["bands"],
            json!([
            {"item_id":1,"lines":[{"local_line":1,"cloud_line":1,"status":"same"},
                {"local_line":3,"cloud_line":2,"status":"different"}]},
            {"item_id":4,"lines":[{"local_line":1,"cloud_line":5,"status":"different"}]}])
        );
        assert_eq!(result["unplaced_cloud_lines"], json!([4]));
    }

    #[test]
    fn withholds_ties_repeats_markers_weak_overlap_and_crossings() {
        for (a, b) in [
            ("One two", "One two\nOne two"),
            ("One two\nOne two", "One two"),
            ("One two three", "One two four\nOne two five"),
            ("First row\nSecond row", "Second row\nFirst row"),
            ("the [unclear] [obscured]", "the [unclear] [obscured]"),
            ("a a a", "a b b"),
            ("same words", "words same"),
            ("1234", "1234"),
            ("a b c d", "a b e f"),
        ] {
            let result = align(&json!([band(1, a)]), b);
            assert_eq!(
                result["unplaced_cloud_lines"].as_array().unwrap().len(),
                b.lines().count(),
                "{a}"
            );
            assert!(result["bands"][0]["lines"]
                .as_array()
                .unwrap()
                .iter()
                .all(|l| l["cloud_line"].is_null()));
        }
    }

    #[test]
    fn limits_do_not_publish_partial_correspondences() {
        for long in [
            "word ".repeat(MAX_WORDS + 1),
            "x\n".repeat(MAX_LINES + 1),
            "!".repeat(65537),
        ] {
            let result = align(&json!([band(1, "a b"), band(2, &long)]), "a b");
            assert_eq!(result, json!({"policy":POLICY,"status":"limit"}));
            assert_eq!(align(&json!([band(1, "a b")]), &long)["status"], "limit");
        }
    }
}
