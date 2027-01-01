//! Conditional observations, never replacements for a primary reading.
//! Visual omissions take priority over optional handwriting comparisons.
use super::{handwriting, historical, regions, visual, Item, LocalGrant, Page, COMPARISONS};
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

fn primary_frame(page: &Page, item: &Item) -> Result<Frame, Abort> {
    let frame = crate::Crop::new(page.width, page.height, &page.pixels)
        .map_err(|_| Abort::InvalidCrop)?
        .line_frame(item.bounds.map(|n| n as u32))
        .ok_or(Abort::InvalidCrop)?;
    let hash = hex(&Sha256::digest(&frame.pixels).into());
    if item.attempts.iter().any(|a| a["frame_sha256"] != hash) {
        return Err(Abort::InvalidReport);
    }
    Ok(frame)
}

impl Evidence {
    fn new(item: &Item, items: &[Item], remaining: usize, started: Instant) -> Self {
        let masked = items
            .iter()
            .any(|m| m.role == "mask" && regions::overlaps(item.bounds, m.bounds));
        let reason = if masked || !item.sensitivity.is_empty() {
            Some("protected_context")
        } else if remaining == 0 {
            Some("attempt_budget")
        } else if started.elapsed() >= START_BEFORE {
            Some("time_budget")
        } else {
            None
        };
        Self {
            status: "skipped",
            reason,
            context_ids: context(item, items),
            attempts: vec![],
        }
    }

    fn record(
        &mut self,
        frame: &Frame,
        reply: Result<Option<String>, Failure>,
        comparison: Option<(&str, &str, &str, &Item)>,
    ) {
        let (status, text, failure) = match reply {
            Ok(Some(t)) if !t.trim().is_empty() => ("candidate", Some(t), None),
            Ok(text) => ("unread", text, None),
            Err(err) => ("failed", None, Some(format!("{err:?}"))),
        };
        self.status = status;
        let mut attempt = json!({"status":status,"text":text,"failure":failure,
            "bounds":frame.bounds,"width":frame.width,"height":frame.height,"padding":PADDING,
            "frame_sha256":hex(&Sha256::digest(&frame.pixels).into()),"calibrated":false});
        if let Some((engine, trigger, pin, item)) = comparison {
            if status == "candidate" && item.attempts.iter().any(|a| a["text"] != attempt["text"]) {
                self.status = "disagreement";
            }
            if let (Some(vision), Some(other)) = (item.text(), attempt["text"].as_str()) {
                attempt["word_differences"] = handwriting::differences(vision, other);
            }
            attempt["engine"] = json!(engine);
            attempt["trigger"] = json!(trigger);
            attempt["runtime_sha256"] = json!(pin);
            attempt["preparation"] = json!("primary-padded-v1");
            attempt["scale"] = json!(1);
        } else {
            attempt["engine"] = json!("apple_vision");
            attempt["preparation"] = json!("ink-contrast-2x-v1");
            attempt["scale"] = json!(2);
        }
        self.attempts.push(attempt);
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
        let mut comparisons = 0;
        let primary_pairs = items.iter().filter(|i| i.attempts.len() == 2).count();
        let comparison_limit =
            handwriting::MAX_LINES.min(COMPARISONS.saturating_sub(primary_pairs));
        let mut order: Vec<_> = (0..items.len())
            .filter(|&i| {
                let item = &items[i];
                !item.attempts.is_empty() && item.attempts.iter().all(|a| a["status"] == "unread")
            })
            .collect();
        // Prefer localized evidence over broad bands that may be whitespace.
        order.sort_by_key(|&i| items[i].role == "band");
        let mut queue: Vec<_> = order.into_iter().map(|i| (i, None)).collect();
        if let Some(runtime) = &self.handwriting {
            queue.extend(items.iter().enumerate().filter_map(|(i, item)| {
                handwriting::trigger(item, items).map(|reason| (i, Some((runtime, reason))))
            }));
        }
        for (i, comparison) in queue {
            let item = &items[i];
            let mut evidence = Evidence::new(item, items, limit - used, started);
            if evidence.reason.is_some() {
                items[i].recovery = Some(evidence);
                continue;
            }
            if let Some((runtime, trigger)) = comparison {
                if comparisons == comparison_limit {
                    evidence.reason = Some("comparison_budget");
                } else {
                    let frame = primary_frame(page, item)?;
                    check()?;
                    let reply = runtime.read(&frame, &dispatch)?;
                    check()?;
                    evidence.record(
                        &frame,
                        reply,
                        Some(("trocr_small_handwritten", trigger, &runtime.pin, item)),
                    );
                    comparisons += 1;
                }
            } else if let Some(frame) = visual::prepare(page, item.bounds, item.role) {
                check()?;
                let reply = recognize(&self.recognizer, &self.vision, &frame, &dispatch);
                check()?;
                evidence.record(&frame, reply, None);
            } else {
                evidence.reason = Some("insufficient_ink_or_crop_limit");
            }
            used += evidence.attempts.len();
            items[i].recovery = Some(evidence);
        }
        // One model load for the page. Keep the older recovery order and
        // never replace an earlier attempt or consume its reserved slot.
        let mut aps = Value::Null;
        if let Some(runtime) = &self.historical {
            let cap =
                historical::MAX_LINES.min(COMPARISONS.saturating_sub(primary_pairs + comparisons));
            let mut pixels = 0;
            let mut frames = Vec::new();
            let mut pending = Vec::new();
            for i in 0..items.len() {
                let item = &items[i];
                if !historical::eligible(item)
                    || item
                        .recovery
                        .as_ref()
                        .is_some_and(|r| !r.attempts.is_empty())
                {
                    continue;
                }
                let mut evidence = Evidence::new(item, items, limit - used, started);
                if evidence.reason.is_none() {
                    if frames.len() == cap {
                        evidence.reason = Some("comparison_budget");
                    } else {
                        let frame = primary_frame(page, item)?;
                        if pixels + frame.pixels.len() > crate::MAX_PIXELS {
                            evidence.reason = Some("batch_pixels");
                        } else {
                            pixels += frame.pixels.len();
                            frames.push(frame);
                            pending.push((i, evidence));
                            used += 1;
                            continue;
                        }
                    }
                }
                items[i].recovery = Some(evidence);
            }
            if !frames.is_empty() {
                let data = historical::encode(&frames)?;
                check()?;
                let bytes = runtime.batch(&data, &dispatch)?;
                check()?;
                let outcomes = historical::decode(&bytes, frames.len())?;
                for (((i, mut evidence), frame), outcome) in
                    pending.into_iter().zip(&frames).zip(outcomes)
                {
                    evidence.record(
                        frame,
                        outcome,
                        Some((
                            historical::ENGINE,
                            "historical_line",
                            &runtime.pin,
                            &items[i],
                        )),
                    );
                    items[i].recovery = Some(evidence);
                }
            }
            aps = json!({"engine":historical::ENGINE,"policy":"historical-lines-v1","runtime_sha256":runtime.pin,"comparison_limit":cap,"attempts":frames.len(),"pixels":pixels});
        }
        for i in 0..items.len() {
            let Some(mut evidence) = items[i].recovery.take() else {
                continue;
            };
            let item = &items[i];
            if matches!(evidence.status, "candidate" | "disagreement") {
                candidates += 1;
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
            json!({"policy":"local-recovery-v3","attempt_limit":limit,"attempts":used,"historical":aps,
            "prepared_regions":used,"regions_with_readings":candidates,
            "handwriting":self.handwriting.as_ref().map(|runtime|json!({"policy":"cursive-conflict-v1","engine":"trocr_small_handwritten","runtime_sha256":runtime.pin,"comparison_limit":comparison_limit,"attempts":comparisons}))}),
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
