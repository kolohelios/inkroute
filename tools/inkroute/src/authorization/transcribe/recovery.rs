//! Conditional observations, never replacements for a primary reading. Only
//! explicit no-text results can admit a different preparation of the pixels.
use super::{regions, visual, Item, LocalGrant, Page};
use crate::authorization::{digest, supervision::recognize, Dispatch, Launchers};
use crate::execution::{Abort, Frame, PADDING};
use crate::plan::Engine;
use crate::report::hex;
use crate::Failure;
use serde::Serialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::time::{Duration, Instant};

const MAX_EXTRA: usize = 24;
// Leave headroom for ordinary worker teardown. The enclosing page deadline
// and cancellation monitor still apply during all preparation and inference.
const START_BEFORE: Duration = Duration::from_secs(110);

#[derive(Serialize)]
pub(super) struct Evidence {
    status: &'static str,
    reason: Option<&'static str>,
    context_ids: Vec<usize>,
    attempts: Vec<Value>,
}

impl Evidence {
    fn record(&mut self, frame: &Frame, reply: Result<Option<String>, Failure>) {
        let (status, text, failure) = match reply {
            Ok(Some(t)) if !t.trim().is_empty() => ("candidate", Some(t), None),
            Ok(text) => ("unread", text, None),
            Err(err) => ("failed", None, Some(format!("{err:?}"))),
        };
        self.status = status;
        self.attempts.push(json!({
            "engine":"apple_vision","status":status,"text":text,"failure":failure,
            "bounds":frame.bounds,"width":frame.width,"height":frame.height,
            "preparation":"ink-contrast-2x-v1","padding":PADDING,"scale":2,
            "frame_sha256":hex(&Sha256::digest(&frame.pixels).into()),"calibrated":false
        }));
    }
}

// This is a post-recognition cross-reference, never a spelling change or
// a vote. Require the entire literal reading on whitespace boundaries.
fn repeated(reading: &str, passage: &str) -> bool {
    if reading
        .chars()
        .filter(|c| c.is_alphanumeric())
        .take(4)
        .count()
        < 4
    {
        return false;
    }
    let words = |s: &str| format!(" {} ", s.split_whitespace().collect::<Vec<_>>().join(" "));
    words(passage).contains(&words(reading))
}

fn context(item: &Item, items: &[Item]) -> Vec<usize> {
    // Link nearby independent readings for the reviewer. Never assign a
    // band's words to a particular label, cell or person, or feed them back.
    let mut ids = item.context_ids.clone();
    for other in items {
        if other.id != item.id
            && other.text().is_some()
            && !ids.contains(&other.id)
            && (item.role == "band" || other.role == "band")
            && regions::overlaps(item.bounds, other.bounds)
        {
            ids.push(other.id);
            if ids.len() >= 8 {
                break;
            }
        }
    }
    ids
}

impl LocalGrant<'_> {
    pub(super) fn recover(
        &self,
        page: &Page,
        items: &mut [Item],
        launchers: &Launchers,
        spare: usize,
        started: Instant,
    ) -> Result<Value, Abort> {
        let dispatch = Dispatch(&self.state);
        let check = || {
            if dispatch.revoked() {
                return Err(Abort::Stale);
            }
            for (engine, hash) in launchers {
                let path = match engine {
                    Engine::AppleVision => &self.vision,
                    Engine::Revcity => &self.revcity.as_ref().ok_or(Abort::InvalidPlan)?.worker,
                };
                if digest::launcher(path) != *hash {
                    return Err(Abort::Stale);
                }
            }
            Ok(())
        };
        let limit = spare.min(MAX_EXTRA);
        let mut used = 0;
        let mut candidates = 0;
        let mut eligible = 0;
        let mut order: Vec<_> = (0..items.len())
            .filter(|&i| {
                let item = &items[i];
                !item.attempts.is_empty() && item.attempts.iter().all(|a| a["status"] == "unread")
            })
            .collect();
        // Prefer localized evidence over broad bands that may be whitespace.
        order.sort_by_key(|&i| items[i].role == "band");
        for i in order {
            let item = &items[i];
            let mut evidence = Evidence {
                status: "skipped",
                reason: None,
                context_ids: context(item, items),
                attempts: vec![],
            };
            let masked = items
                .iter()
                .any(|m| m.role == "mask" && regions::overlaps(item.bounds, m.bounds));
            if masked || !item.sensitivity.is_empty() {
                evidence.reason = Some("protected_context");
            } else if used == limit {
                evidence.reason = Some("attempt_budget");
            } else if started.elapsed() >= START_BEFORE {
                evidence.reason = Some("time_budget");
            } else if let Some(frame) = visual::prepare(page, item.bounds, item.role) {
                eligible += 1;
                check()?;
                let reply = recognize(&self.recognizer, &self.vision, &frame, &dispatch);
                check()?;
                evidence.record(&frame, reply);
                used += 1;
                if evidence.status == "candidate" {
                    candidates += 1;
                }
            } else {
                evidence.reason = Some("insufficient_ink_or_crop_limit");
            }
            for attempt in &mut evidence.attempts {
                if let Some(reading) = attempt["text"].as_str() {
                    let matches: Vec<_> = evidence
                        .context_ids
                        .iter()
                        .copied()
                        .filter(|&id| {
                            let other = &items[id - 1];
                            regions::overlaps(other.bounds, item.bounds)
                                && other.attempts.iter().any(|a| {
                                    a["text"].as_str().is_some_and(|s| repeated(reading, s))
                                })
                        })
                        .collect();
                    attempt["also_seen_in"] = json!(matches);
                }
            }
            items[i].recovery = Some(evidence);
        }
        check()?;
        Ok(
            json!({"policy":"unread-visual-v1","attempt_limit":limit,"attempts":used,
            "prepared_regions":eligible,"regions_with_readings":candidates}),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::repeated;
    #[test]
    fn no_substrings_fragment_votes_or_fuzzy_corrections() {
        assert!(repeated("Ink Lane", "At Ink\nLane today"));
        for s in ["Pink Lane", "Ink Lane!", "Ink Bay Lane", "ink lane"] {
            assert!(!repeated("Ink Lane", s));
        }
        assert!(!repeated("12", "Room 12"));
    }
}
