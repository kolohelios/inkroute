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
    #[serde(skip_serializing_if = "Option::is_none")]
    deferred_for_item_id: Option<usize>,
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
    fn protected(item: &Item, items: &[Item]) -> bool {
        !item.sensitivity.is_empty()
            || items
                .iter()
                .any(|m| m.role == "mask" && regions::overlaps(item.bounds, m.bounds))
    }

    fn new(item: &Item, items: &[Item], remaining: usize, started: Instant) -> Self {
        let reason = if Self::protected(item, items) {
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
            deferred_for_item_id: None,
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

struct HistoricalBatch {
    pending: Vec<(usize, Evidence)>,
    frames: Vec<Frame>,
    pixels: usize,
}

// A mixed-layout text fragment can precede a whole writing line covering
// the same ink. Give that line the fragment's turn, but only defer the
// fragment if its covering frame actually fits. Never reorder the report.
fn historical_batch(
    page: &Page,
    items: &mut [Item],
    cap: usize,
    remaining: usize,
    started: Instant,
) -> Result<HistoricalBatch, Abort> {
    let queue: Vec<_> = (0..items.len())
        .filter(|&i| {
            historical::eligible(&items[i])
                && items[i]
                    .recovery
                    .as_ref()
                    .is_none_or(|r| r.attempts.is_empty())
        })
        .collect();
    let windows: Vec<_> = queue
        .iter()
        .copied()
        .filter(|&i| items[i].role == "writing" && !Evidence::protected(&items[i], items))
        .collect();
    let order: Vec<_> = queue
        .into_iter()
        .map(|i| {
            let item = &items[i];
            let cover = if item.role == "text" && !Evidence::protected(item, items) {
                let [x, y, w, h] = item.bounds;
                windows.iter().copied().find(|&j| {
                    let [u, v, a, b] = items[j].bounds;
                    u <= x
                        && v <= y
                        && x + w <= u + a
                        && y + h <= v + b
                        && item.bounds != items[j].bounds
                })
            } else {
                None
            };
            (i, cover)
        })
        .collect();
    let mut pending = vec![];
    let mut frames = vec![];
    let mut pixels = 0;
    // Multiple fragments can share one window. Store both admission and
    // rejection so neither its regular turn nor a second fragment retries it.
    let mut admitted = vec![None; items.len()];
    let mut admit = |i: usize, covering: Option<usize>| -> Result<bool, Abort> {
        if let Some(result) = admitted[i] {
            return Ok(result);
        }
        let item = &items[i];
        let mut evidence = Evidence::new(item, items, remaining - frames.len(), started);
        evidence.deferred_for_item_id = covering.map(|j| items[j].id);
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
                    admitted[i] = Some(true);
                    return Ok(true);
                }
            }
        }
        items[i].recovery = Some(evidence);
        admitted[i] = Some(false);
        Ok(false)
    };
    let mut deferred = vec![];
    for (i, cover) in order {
        if let Some(j) = cover {
            if admit(j, None)? {
                deferred.push((i, j));
                continue;
            }
        }
        admit(i, None)?;
    }
    for (i, j) in deferred {
        admit(i, Some(j))?;
    }
    Ok(HistoricalBatch {
        pending,
        frames,
        pixels,
    })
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
            let HistoricalBatch {
                pending,
                frames,
                pixels,
            } = historical_batch(page, items, cap, limit - used, started)?;
            let item_ids: Vec<_> = pending.iter().map(|(i, _)| items[*i].id).collect();
            used += frames.len();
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
            aps = json!({"engine":historical::ENGINE,"policy":"historical-lines-v3",
                "runtime_sha256":runtime.pin,"comparison_limit":cap,"attempts":frames.len(),
                "pixels":pixels,"item_ids":item_ids});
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
    use super::*;

    fn position(page: &Page, item: &mut Item, bounds: [usize; 4]) {
        item.bounds = bounds;
        item.attempts.clear();
        let frame = primary_frame(page, item).unwrap();
        let digest = hex(&Sha256::digest(&frame.pixels).into());
        item.attempts
            .push(json!({"text":"Ink Lane","frame_sha256":digest}));
    }

    fn sample(roles: &[&'static str]) -> (Page, Vec<Item>) {
        let page = Page {
            width: 240,
            height: 600,
            pixels: vec![211; 240 * 600],
        };
        let mut items = vec![];
        for (n, role) in roles.iter().enumerate() {
            let bounds = [10, n * 30, 210, 25];
            regions::add(&mut items, role, n + 1, bounds);
            let item = &mut items[n];
            item.mixed_line = *role == "text";
            item.status = "candidate";
            position(&page, item, bounds);
        }
        (page, items)
    }

    #[test]
    fn manuscript_lines_get_first_access_without_reordering_items() {
        let mut roles = vec!["text"; 4];
        roles.extend(["writing"; 10]);
        let (page, mut items) = sample(&roles);
        // Two pieces inside #6, one inside #5, one independent text line.
        position(&page, &mut items[0], [10, 155, 80, 10]);
        position(&page, &mut items[1], [120, 155, 80, 10]);
        position(&page, &mut items[2], [10, 125, 80, 10]);
        let batch = historical_batch(
            &page,
            &mut items,
            historical::MAX_LINES,
            MAX_EXTRA,
            Instant::now(),
        )
        .unwrap();
        let ids: Vec<_> = batch.pending.iter().map(|(i, _)| items[*i].id).collect();
        assert_eq!(ids, [6, 5, 4, 7, 8, 9, 10, 11, 12, 13, 14, 1]);
        assert_eq!(batch.frames.len(), ids.len());
        assert_eq!(batch.pending[11].1.deferred_for_item_id, Some(6));
        assert_eq!(
            items[1].recovery.as_ref().unwrap().deferred_for_item_id,
            Some(6)
        );
        assert_eq!(
            items[2].recovery.as_ref().unwrap().deferred_for_item_id,
            Some(5)
        );
        for (id, frame) in ids.iter().zip(batch.frames) {
            assert_eq!(frame.bounds, items[id - 1].bounds.map(|n| n as u32));
        }
        for (i, item) in items.iter().enumerate() {
            assert_eq!(item.id, i + 1);
            assert_eq!(item.role, roles[i]);
            assert_eq!(
                item.recovery.as_ref().and_then(|e| e.reason),
                matches!(item.id, 2 | 3).then_some("comparison_budget")
            );
        }
    }

    #[test]
    fn partial_overlap_equal_bounds_and_protected_covers_keep_the_original_turn() {
        for (bounds, protected) in [
            ([9, 35, 80, 10], false),
            ([10, 30, 210, 25], false),
            ([15, 35, 80, 10], true),
        ] {
            let (page, mut items) = sample(&["text", "writing"]);
            position(&page, &mut items[0], bounds);
            if protected {
                items[1].sensitivity.push("health");
            }
            let batch = historical_batch(&page, &mut items, 1, 1, Instant::now()).unwrap();
            assert_eq!(batch.pending[0].0, 0);
        }
    }

    #[test]
    fn protected_ineligible_and_already_compared_windows_never_take_a_slot() {
        let (page, mut items) = sample(&[
            "text", "text", "writing", "writing", "writing", "writing", "mask",
        ]);
        items[2].sensitivity.push("identifier");
        items[3].status = "unread";
        let mut prior = Evidence::new(&items[4], &items, 1, Instant::now());
        prior
            .attempts
            .push(json!({"engine":"trocr_small_handwritten"}));
        items[4].recovery = Some(prior);
        items[6].bounds = items[5].bounds;
        let batch =
            historical_batch(&page, &mut items, historical::MAX_LINES, 1, Instant::now()).unwrap();
        assert_eq!(batch.pending.len(), 1);
        assert_eq!(batch.pending[0].0, 0);
        let reason = |i: usize| items[i].recovery.as_ref().and_then(|e| e.reason);
        assert_eq!(reason(1), Some("attempt_budget"));
        assert_eq!(reason(2), Some("protected_context"));
        assert!(items[3].recovery.is_none());
        assert_eq!(items[4].recovery.as_ref().unwrap().attempts.len(), 1);
        assert_eq!(reason(5), Some("protected_context"));
    }

    #[test]
    fn oversized_second_window_leaves_room_for_a_smaller_fragment() {
        let (_, mut items) = sample(&["writing", "text", "writing"]);
        let page = Page {
            width: 2048,
            height: 2048,
            pixels: vec![211; 2048 * 2048],
        };
        position(&page, &mut items[0], [0, 0, 2048, 1024]);
        position(&page, &mut items[1], [10, 1100, 210, 25]);
        position(&page, &mut items[2], [0, 1024, 2048, 1024]);
        let batch = historical_batch(&page, &mut items, 2, 2, Instant::now()).unwrap();
        assert_eq!(
            batch.pending.iter().map(|p| p.0).collect::<Vec<_>>(),
            [0, 1]
        );
        assert_eq!(
            items[2].recovery.as_ref().unwrap().reason,
            Some("batch_pixels")
        );
        assert!(batch.pixels <= crate::MAX_PIXELS);
    }

    #[test]
    fn priority_does_not_bypass_frame_integrity_or_exhausted_limits() {
        let (page, mut items) = sample(&["text", "writing"]);
        position(&page, &mut items[0], [15, 35, 100, 12]);
        items[1].attempts[0]["frame_sha256"] = json!("changed");
        let empty = historical_batch(&page, &mut items, 0, 12, Instant::now()).unwrap();
        assert!(empty.frames.is_empty());
        assert!(matches!(
            historical_batch(&page, &mut items, 1, 1, Instant::now()),
            Err(Abort::InvalidReport)
        ));
    }

    #[test]
    fn no_substrings_fragment_votes_or_fuzzy_corrections() {
        assert!(repeated("Ink Lane", "At Ink\nLane today"));
        for s in ["Pink Lane", "Ink Lane!", "Ink Bay Lane", "ink lane"] {
            assert!(!repeated("Ink Lane", s));
        }
        assert!(!repeated("12", "Room 12"));
    }
}
