//! Propose line correspondences and point to existing crops, never new readings.
use serde_json::{json, Value};

mod spelling;
mod windows;

const POLICY: &str = "band-lines-v2";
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

struct Pairs {
    words: Vec<Option<usize>>,
    spelling: Option<Vec<Option<usize>>>,
}

fn pairs(local: &[Line<'_>], cloud: &[Line<'_>]) -> Pairs {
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
    // Keep the original pass independent. Reject new proposals that cross a
    // retained word pair, then withhold both sides of any remaining inversion.
    let words = ordered(&mutual, &mutual);
    let spelling = spelling::propose(local, cloud, &left, &right).map(|proposals| {
        let compatible = ordered(&proposals, &words);
        ordered(&compatible, &compatible)
    });
    Pairs { words, spelling }
}

fn ordered(proposals: &[Option<usize>], anchors: &[Option<usize>]) -> Vec<Option<usize>> {
    proposals
        .iter()
        .enumerate()
        .map(|(i, best)| {
            best.filter(|&j| {
                anchors[..i].iter().flatten().all(|&k| k < j)
                    && anchors[i + 1..].iter().flatten().all(|&k| k > j)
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
    let matches = pairs(&local.lines, &cloud.lines);
    let spelling = if matches.spelling.is_some() {
        "checked"
    } else {
        "limit"
    };
    let mut i = 0;
    let mut bands = Vec::new();
    for group in local.lines.chunk_by(|a, b| a.band == b.band) {
        let mut lines = Vec::new();
        for line in group {
            let extra = matches.spelling.as_ref().and_then(|v| v[i]);
            let other = matches.words[i].or(extra).map(|j| {
                used[j] = true;
                &cloud.lines[j]
            });
            let status = match other {
                Some(b) if b.raw == line.raw => "same",
                Some(_) => "different",
                None => "unplaced",
            };
            let mut entry = json!({"local_line":line.number, "cloud_line":other.map(|b| b.number), "status":status});
            if extra.is_some() {
                entry["basis"] = json!("spelling");
            }
            lines.push(entry);
            i += 1;
        }
        bands.push(json!({"item_id":group[0].band, "lines":lines}));
    }
    let unplaced: Vec<_> = cloud
        .lines
        .iter()
        .zip(used)
        .filter_map(|(b, used)| (!used).then_some(b.number))
        .collect();
    let mut alignment = json!({"policy":POLICY, "status":"ready", "spelling":spelling, "bands":bands, "unplaced_cloud_lines":unplaced});
    windows::annotate(items.as_array()?, &mut alignment);
    Some(alignment)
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
    fn spelling_reconnects_joined_and_misspelled_words_without_moving_anchors() {
        let local = json!([
            band(1, "North road\nThe hístoricalmanuscrlpt collectlon"),
            band(3, "South road")
        ]);
        let result = align(
            &local,
            "North road\nOther line\nThe hístorical manuscript collection\nSouth road",
        );
        assert_eq!(result["spelling"], "checked");
        assert_eq!(
            result["bands"][0]["lines"][1],
            json!({"local_line":2,"cloud_line":3,"status":"different","basis":"spelling"})
        );
        assert_eq!(result["bands"][1]["lines"][0]["cloud_line"], 4);
        assert_eq!(result["unplaced_cloud_lines"], json!([2]));
    }

    #[test]
    fn no_spelling_links_for_short_numeric_repeated_or_nearly_tied_lines() {
        let a = "Hist0rical manuscrlpt collection";
        let b = "Historical manuscript collection";
        let c = "Historical manuscript collections";
        for (local, cloud) in [
            ("Nora Valc", "Nora Vale"),
            ("1812 34567890123456789", "1813 34567890123456789"),
            ("[unclear] [obscured] name", "[unclear] [obscured] names"),
            (a, &format!("{b}\n{b}")),
            (a, &format!("{b}\n{c}")),
            (&format!("{b}\n{c}"), a),
            ("Completely unrelated words", b),
        ] {
            let result = align(&json!([band(1, local)]), cloud);
            assert!(
                result["bands"][0]["lines"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .all(|l| l["cloud_line"].is_null()),
                "{local}"
            );
        }
    }

    #[test]
    fn word_competitors_and_order_veto_otherwise_plausible_proposals() {
        let a = "Historical manuscript collection";
        let b = "Historlcal manuscrlpt collectlon";
        let c = "Benevolent association members";
        let d = "Benevoient assoclation mernbers";
        for (local, cloud) in [
            (format!("{a}\nNorth road"), format!("North road\n{b}")),
            (format!("{a}\n{c}"), format!("{d}\n{b}")),
            (
                format!("{a}\n{b}"),
                format!("{a}\nHistorical manuscript collectlon"),
            ),
            (
                a.to_owned(),
                format!("{b}\nHistorical manuscript list\nHistorical manuscript record"),
            ),
        ] {
            let result = align(&json!([band(1, &local)]), &cloud);
            assert!(!result.to_string().contains("\"basis\""));
        }
    }

    #[test]
    fn exhausting_character_budget_discards_only_the_new_pass() {
        let long_a = format!("a {}", "x".repeat(6000));
        let long_b = format!("b {}", "x".repeat(6000));
        let result = align(
            &json!([
                band(1, "North road\nHist0rical manuscrlpt collection"),
                band(2, &long_a)
            ]),
            &format!("North road\nHistorical manuscript collection\n{long_b}"),
        );
        assert_eq!(result["spelling"], "limit");
        assert_eq!(result["bands"][0]["lines"][0]["status"], "same");
        assert_eq!(result["unplaced_cloud_lines"], json!([2, 3]));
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
