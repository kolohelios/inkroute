//! Local line comparisons only. A generative reader must not supply the
//! first text on an apparently empty region, rule, diagram or mark.
use super::{regions, Item, LocalGrant};
use crate::authorization::{normal, supervision, Dispatch};
use crate::execution::{Abort, Frame};
use crate::Failure;
use std::{path::PathBuf, process::Command};

pub(super) const MAX_LINES: usize = 4;
pub(super) struct Installation {
    root: PathBuf,
    pub(super) pin: String,
    python: PathBuf,
    worker: PathBuf,
}

impl LocalGrant<'_> {
    /// Authorize the pinned offline TrOCR installation for this page only.
    /// Python and worker must be trusted, outside the independently pinned tree.
    pub fn with_trocr(
        mut self,
        root: PathBuf,
        pin: String,
        python: PathBuf,
        worker: PathBuf,
    ) -> Result<Self, Abort> {
        self.handwriting = Some(Installation::new(root, pin, python, worker)?);
        Ok(self)
    }

    /// Authorize the separate APS historical English model for this page.
    pub fn with_aps(
        mut self,
        root: PathBuf,
        pin: String,
        python: PathBuf,
        worker: PathBuf,
    ) -> Result<Self, Abort> {
        self.historical = Some(Installation::new(root, pin, python, worker)?);
        Ok(self)
    }
}

impl Installation {
    fn new(root: PathBuf, pin: String, python: PathBuf, worker: PathBuf) -> Result<Self, Abort> {
        if !cfg!(all(target_os = "macos", target_arch = "aarch64"))
            || !normal(&root)
            || [&python, &worker]
                .iter()
                .any(|p| !normal(p) || p.starts_with(&root))
            || pin.len() != 64
            || !pin
                .bytes()
                .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
        {
            return Err(Abort::InvalidPlan);
        }
        Ok(Self {
            root,
            pin,
            python,
            worker,
        })
    }

    pub(super) fn batch(&self, data: &[u8], dispatch: &Dispatch<'_>) -> Result<Vec<u8>, Abort> {
        let mut command = Command::new(&self.python);
        command
            .arg("-IBS")
            .arg(&self.worker)
            .arg(&self.root)
            .arg(&self.pin);
        supervision::historical(command, data, dispatch)
    }

    fn command(&self, verify: bool) -> Command {
        let mut command = Command::new("/usr/bin/sandbox-exec");
        command
            .args([
                "-p",
                "(version 1)(allow default)(deny network*)(deny process-fork)(deny file-write*)",
            ])
            .arg(&self.python)
            .arg("-IBS")
            .arg(&self.worker);
        if verify {
            command.arg("--verify");
        }
        command.arg(&self.root).arg(&self.pin);
        command
    }
    pub(super) fn verify(&self, dispatch: &Dispatch<'_>) -> Result<(), Abort> {
        supervision::handwriting(self.command(true), None, dispatch).map(|_| ())
    }
    pub(super) fn read(
        &self,
        frame: &Frame,
        dispatch: &Dispatch<'_>,
    ) -> Result<Result<Option<String>, Failure>, Abort> {
        let bytes = supervision::handwriting(self.command(false), Some(frame), dispatch)?;
        if bytes.trim_ascii() == br#"{"version":1,"failure":"failed"}"# {
            return Ok(Err(Failure::Failed));
        }
        let text = crate::worker::decode(&bytes).map_err(|_| Abort::InvalidReport)?;
        if text
            .as_ref()
            .is_some_and(|t| t.contains(['\r', '\n', '\u{2028}', '\u{2029}']))
        {
            return Ok(Err(Failure::Malformed));
        }
        Ok(Ok(text))
    }
}

// Only for detecting a discrepancy. Preserve verbatim text in every attempt.
fn words(s: &str) -> String {
    s.split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
        .to_lowercase()
}

pub(super) fn trigger(item: &Item, items: &[Item]) -> Option<&'static str> {
    if !item.cursive || !matches!(item.status, "candidate" | "disagreement") {
        return None;
    }
    let line = words(item.text()?);
    if line.chars().filter(|c| c.is_alphabetic()).take(4).count() < 4 {
        return None;
    }
    if item.status == "disagreement" {
        let second = words(item.attempts.get(1)?["text"].as_str()?);
        return (!second.is_empty() && second != line).then_some("reader_disagreement");
    }
    if item.attempts.len() != 1 {
        return None;
    }
    let mut seen = false;
    for band in items.iter().filter(|b| {
        b.role == "band" && b.status == "candidate" && regions::overlaps(b.bounds, item.bounds)
    }) {
        let passage = words(band.text()?);
        if passage.is_empty() {
            continue;
        }
        if format!(" {passage} ").contains(&format!(" {line} ")) {
            return None;
        }
        seen = true;
    }
    seen.then_some("band_mismatch")
}

// These are text positions, never pixel positions or independent word votes.
// Decline alignment on different token counts or long sequences. The complete
// readings (including punctuation and combining marks) remain authoritative.
pub(super) fn differences(vision: &str, other: &str) -> serde_json::Value {
    fn tokens(text: &str) -> Vec<&str> {
        text.split(|c: char| !c.is_alphanumeric())
            .filter(|s| !s.is_empty())
            .take(33)
            .collect()
    }
    let (a, b) = (tokens(vision), tokens(other));
    if a.is_empty()
        || a.len() != b.len()
        || a.len() > 32
        || a.iter().chain(&b).any(|s| s.len() > 128)
    {
        return serde_json::Value::Null;
    }
    let mut result = vec![];
    for (index, (a, b)) in a.into_iter().zip(b).enumerate() {
        if a == b {
            continue;
        }
        let prefix: usize = a
            .chars()
            .zip(b.chars())
            .take_while(|(x, y)| x == y)
            .map(|(x, _)| x.len_utf8())
            .sum();
        let suffix: usize = a[prefix..]
            .chars()
            .rev()
            .zip(b[prefix..].chars().rev())
            .take_while(|(x, y)| x == y)
            .map(|(x, _)| x.len_utf8())
            .sum();
        result.push(serde_json::json!({"position":index+1,"vision":a,"other":b,"common_prefix_bytes":prefix,"common_suffix_bytes":suffix}));
    }
    serde_json::Value::Array(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn literal_word_differences_do_not_guess_segmentation() {
        assert!(differences("a bc", "abc").is_null());
        assert!(differences("a ".repeat(33).as_str(), "b ".repeat(33).as_str()).is_null());
        assert_eq!(differences("x y.", "x y ."), json!([]));
        assert_eq!(
            differences("An Élie", "An Élise"),
            json!([{"position":2,"vision":"Élie","other":"Élise","common_prefix_bytes":4,"common_suffix_bytes":1}])
        );
    }

    #[test]
    fn requires_positive_script_and_conflicting_text() {
        let mut items = vec![];
        regions::add(&mut items, "band", 1, [0, 0, 200, 120]);
        regions::add(&mut items, "text", 1, [20, 30, 160, 40]);
        for (item, text) in items.iter_mut().zip(["From Pearl Lane", "Pine Lane"]) {
            item.status = "candidate";
            item.attempts
                .push(json!({"text":text,"status":"candidate"}));
        }
        let reason = |items: &[Item]| trigger(&items[1], items);
        assert_eq!(reason(&items), None);
        items[1].cursive = true;
        assert_eq!(reason(&items), Some("band_mismatch"));
        items[0].attempts[0]["text"] = json!("From PINE\nLane.");
        assert_eq!(reason(&items), None);
        items[0].status = "unread";
        assert_eq!(reason(&items), None);
        items[1].status = "disagreement";
        items[1].attempts.push(json!({"text":"Pine Lake"}));
        assert_eq!(reason(&items), Some("reader_disagreement"));
        items[1].attempts[0]["text"] = json!("X 1886");
        assert_eq!(reason(&items), None);
        items[1].attempts[0]["text"] = json!("Pine Lane");
        for status in ["failed", "unread", "limit", "withheld"] {
            items[1].status = status;
            assert_eq!(reason(&items), None);
        }
    }
}
