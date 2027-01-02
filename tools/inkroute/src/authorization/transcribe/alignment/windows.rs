//! Locate a band reading in existing local crops, without using cloud text.
use serde_json::{json, Value};
use std::collections::BTreeSet;

#[cfg(test)]
mod tests;

type Grams = BTreeSet<[char; 4]>;

fn grams(text: &str) -> Grams {
    let key: Vec<_> = text
        .to_lowercase()
        .chars()
        .filter(|c| c.is_alphanumeric())
        .collect();
    key.array_windows::<4>().copied().collect()
}

struct Window {
    id: u64,
    rect: [u32; 4],
    key: Grams,
}

fn bounds(item: &Value) -> Option<[u32; 4]> {
    let [x, y, w, h]: [u32; 4] = serde_json::from_value(item["bounds"].clone()).ok()?;
    x.checked_add(w)?;
    y.checked_add(h)?;
    (w > 0 && h > 0).then_some([x, y, w, h])
}

fn inside([x, y, w, h]: [u32; 4], [bx, by, bw, bh]: [u32; 4]) -> bool {
    x >= bx && y >= by && x + w <= bx + bw && y + h <= by + bh && h <= bh / 2 && h <= w / 3
}

fn primary(item: &Value) -> Option<&str> {
    let attempt = &item["attempts"][0];
    if item["status"] != "candidate"
        || attempt["engine"] != "apple_vision"
        || attempt["status"] != "candidate"
        || !item["sensitivity"].as_array()?.is_empty()
    {
        return None;
    }
    attempt["text"].as_str()
}

#[derive(Default)]
struct Choice {
    index: usize,
    best: usize,
    next: usize,
}

impl Choice {
    fn consider(&mut self, index: usize, score: usize) {
        if score > self.best {
            self.index = index;
            self.next = self.best;
            self.best = score;
        } else {
            self.next = self.next.max(score);
        }
    }

    fn clear(&self) -> Option<usize> {
        (self.best >= 600 && self.best - self.next >= 120).then_some(self.index)
    }
}

fn pair(lines: &[Grams], windows: &[&Window]) -> Vec<Option<usize>> {
    let mut forward: Vec<_> = lines.iter().map(|_| Choice::default()).collect();
    let mut reverse: Vec<_> = windows.iter().map(|_| Choice::default()).collect();
    for (i, line) in lines.iter().enumerate() {
        for (j, window) in windows.iter().enumerate() {
            let shared = line.intersection(&window.key).count();
            if shared == 0 {
                continue;
            }
            // Smaller overlaps also count as competition, but cannot win.
            let score = 2000 * shared / (line.len() + window.key.len());
            forward[i].consider(j, score);
            reverse[j].consider(i, score);
        }
    }
    let matches: Vec<_> = forward
        .iter()
        .enumerate()
        .map(|(i, choice)| {
            choice.clear().filter(|&j| {
                reverse[j].clear() == Some(i)
                    && lines[i].intersection(&windows[j].key).take(10).count() == 10
            })
        })
        .collect();
    // All nonblank local lines compete, including those without a cloud pair.
    // Equal or reversed vertical centers are unsafe for reading-order links.
    let centers: Vec<_> = matches
        .iter()
        .map(|m| {
            m.map(|j| {
                let [_, y, _, h] = windows[j].rect;
                2 * y as usize + h as usize
            })
        })
        .collect();
    super::ordered(&centers, &centers)
        .iter()
        .zip(matches)
        .map(|(center, index)| center.and(index))
        .collect()
}

pub(super) fn annotate(items: &[Value], alignment: &mut Value) {
    let mut windows = Vec::new();
    let mut remaining = 65536usize;
    for item in items {
        if !matches!(item["role"].as_str(), Some("text" | "writing")) {
            continue;
        }
        let (Some(text), Some(rect), Some(id)) = (primary(item), bounds(item), item["id"].as_u64())
        else {
            continue;
        };
        if text.lines().count() != 1 {
            continue;
        }
        let Some(bytes) = remaining.checked_sub(text.len()) else {
            alignment["source_policy"] = json!("local-window-v1");
            alignment["source_status"] = json!("limit");
            return;
        };
        remaining = bytes;
        windows.push(Window {
            id,
            rect,
            key: grams(text),
        });
    }
    if windows.is_empty() {
        return;
    }
    alignment["source_policy"] = json!("local-window-v1");
    alignment["source_status"] = json!("checked");
    let Some(bands) = alignment["bands"].as_array_mut() else {
        return;
    };
    for band in bands {
        let Some(item) = items.iter().find(|a| a["id"] == band["item_id"]) else {
            continue;
        };
        let (Some(text), Some(rect)) = (primary(item), bounds(item)) else {
            continue;
        };
        let candidates: Vec<_> = windows.iter().filter(|w| inside(w.rect, rect)).collect();
        if candidates.is_empty() {
            continue;
        }
        let lines: Vec<_> = text
            .lines()
            .filter(|s| !s.trim().is_empty())
            .map(grams)
            .collect();
        let Some(rows) = band["lines"].as_array_mut() else {
            continue;
        };
        for (row, chosen) in rows.iter_mut().zip(pair(&lines, &candidates)) {
            if let Some(j) = chosen {
                if row["status"] == "different" {
                    row["source_item_id"] = json!(candidates[j].id);
                }
            }
        }
    }
}
