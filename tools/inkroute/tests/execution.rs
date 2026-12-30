use inkroute::{
    execution::{Abort, Outcome},
    plan::Engine::{AppleVision, Revcity},
    Crop,
};
use serde_json::{json, Value};
use std::cell::Cell;

const FULL: [u16; 4] = [0, 0, 10_000, 10_000];
const SUBPIXEL: [u16; 4] = [9_999, 9_999, 1, 1];
const BOTH: &[&str] = &["revcity", "apple_vision"];

fn region(id: usize, kind: &str, bbox: [u16; 4]) -> Value {
    json!({"id": format!("r{id}"), "kind": kind, "bbox": bbox})
}

fn request(available: &[&str], regions: impl IntoIterator<Item = Value>) -> Vec<u8> {
    let regions: Vec<_> = regions.into_iter().collect();
    json!({"version": 1, "page": 7, "available": available, "regions": regions})
        .to_string()
        .into_bytes()
}

fn reject_without_attempt(page: &Crop<'_>, input: &[u8], expected: Abort) {
    assert_eq!(page.preflight_page(input).err(), Some(expected));
}

#[test]
fn comparison_uses_identical_inward_rounded_padded_frames_without_retry() {
    let pixels: Vec<u8> = (0..48).collect();
    let page = Crop::new(8, 6, &pixels).unwrap();
    let input = request(
        BOTH,
        [region(0, "unknown_line", [1_400, 1_800, 6_300, 6_900])],
    );
    let mut expected = vec![255; 28 * 27];
    for (row, source) in [[18, 19, 20, 21], [26, 27, 28, 29], [34, 35, 36, 37]]
        .iter()
        .enumerate()
    {
        let start = (12 + row) * 28 + 12;
        expected[start..start + 4].copy_from_slice(source);
    }

    let checks = Cell::new(0);
    let mut calls = Vec::new();
    let execution = page
        .preflight_page(&input)
        .unwrap()
        .execute(
            || {
                checks.set(checks.get() + 1);
                true
            },
            |frame| frame.bounds,
            |step, engine, frame| {
                // Between callbacks there must be both a postcheck and a precheck.
                assert!(checks.replace(0) >= if calls.is_empty() { 1 } else { 2 });
                calls.push((step, engine));
                assert_eq!(frame.bounds, [2, 2, 4, 3]);
                assert_eq!((frame.width, frame.height), (28, 27));
                assert_eq!(frame.pixels, expected);
                // A per-attempt failure is a value, not a page abort.
                Ok(if engine == AppleVision {
                    "failed"
                } else {
                    "text"
                })
            },
        )
        .unwrap();
    assert_eq!(calls, [(0, AppleVision), (0, Revcity)]);
    assert!(checks.get() >= 2, "last callback postcheck and final check");
    assert_eq!(
        execution.outcomes(),
        [vec![
            Outcome::Attempted("failed"),
            Outcome::Attempted("text")
        ]]
    );
}

#[test]
fn non_dispatch_steps_keep_their_slots_without_requiring_pixel_crops() {
    let page = Crop::new(2, 2, &[0; 4]).unwrap();
    let input = request(
        &["apple_vision"],
        [
            region(0, "mixed", SUBPIXEL),
            region(1, "table", SUBPIXEL),
            region(2, "unknown_line", SUBPIXEL),
            region(3, "cursive_line", SUBPIXEL),
            region(4, "non_text", SUBPIXEL),
            region(5, "print", FULL),
        ],
    );
    let mut calls = Vec::new();
    let execution = page
        .preflight_page(&input)
        .unwrap()
        .execute(
            || true,
            |frame| frame.bounds,
            |step, engine, _| {
                calls.push((step, engine));
                Ok(())
            },
        )
        .unwrap();
    assert_eq!(calls, [(5, AppleVision)]);
    assert_eq!(execution.outcomes().len(), 6);
    assert!(execution.outcomes()[..5].iter().all(Vec::is_empty));
    assert_eq!(execution.outcomes()[5], [Outcome::Attempted(())]);
    assert_eq!(
        execution.metadata(),
        [None, None, None, None, None, Some([0, 0, 2, 2])]
    );
    let plan = serde_json::to_value(execution.plan()).unwrap();
    assert_eq!(plan["page"], 7);
    assert_eq!(plan["review_required"], true);
    for (i, action) in [
        "segment",
        "segment",
        "manual",
        "manual",
        "skip",
        "recognize",
    ]
    .iter()
    .enumerate()
    {
        assert_eq!(plan["steps"][i]["region"]["id"], format!("r{i}"));
        assert_eq!(plan["steps"][i]["action"], *action);
    }
    for i in [2, 3] {
        assert_eq!(plan["steps"][i]["engines"], json!([]));
        assert_eq!(plan["steps"][i]["missing"], json!(["revcity"]));
    }
}

#[test]
fn attempt_cap_counts_comparisons_and_aspect_limited_slots() {
    let pixels = vec![0; 400 * 25];
    let page = Crop::new(400, 25, &pixels).unwrap();
    let rows = || (0..16).map(|i| region(i, "unknown_line", FULL));
    let mut calls = 0;
    let execution = page
        .preflight_page(&request(BOTH, rows()))
        .unwrap()
        .execute(
            || true,
            |_| (),
            |_, _, _| {
                calls += 1;
                Ok(())
            },
        )
        .unwrap();
    assert_eq!(calls, 32);
    assert_eq!(execution.outcomes().len(), 16);
    for step in execution.outcomes() {
        assert_eq!(
            step.as_slice(),
            [Outcome::Attempted(()), Outcome::Attempted(())]
        );
    }

    // The 33rd slot is RevCity-only and would be aspect-limited (424 × 25).
    let input = request(
        BOTH,
        rows().chain([region(16, "cursive_line", [0, 0, 10_000, 400])]),
    );
    reject_without_attempt(&page, &input, Abort::AttemptLimit);
}

#[test]
fn padded_crop_cap_is_inclusive_and_late_crop_failures_prevent_all_attempts() {
    let pixels = vec![0; 2_025 * 2_024];
    let page = Crop::new(2_025, 2_024, &pixels).unwrap();
    let exact_cap = region(0, "print", [0, 0, 9_999, 10_000]);
    let execution = page
        .preflight_page(&request(BOTH, [exact_cap]))
        .unwrap()
        .execute(
            || true,
            |_| (),
            |_, _, frame| {
                assert_eq!((frame.width, frame.height), (2_048, 2_048));
                Ok(frame.pixels.len())
            },
        )
        .unwrap();
    assert_eq!(execution.outcomes(), [vec![Outcome::Attempted(4_194_304)]]);

    for bad_crop in [FULL, SUBPIXEL] {
        let input = request(
            BOTH,
            [
                region(0, "print", [0, 0, 500, 500]),
                region(1, "print", bad_crop),
            ],
        );
        reject_without_attempt(&page, &input, Abort::InvalidCrop);
    }
}

#[test]
fn malformed_late_region_or_truncated_request_prevents_all_attempts() {
    let page = Crop::new(2, 2, &[0; 4]).unwrap();
    let valid = region(0, "print", FULL);
    let bad = request(
        BOTH,
        [valid.clone(), region(1, "print", [0, 1, 10_000, 10_000])],
    );
    reject_without_attempt(&page, &bad, Abort::InvalidPlan);
    let mut truncated = request(BOTH, [valid, region(1, "non_text", FULL)]);
    truncated.pop();
    reject_without_attempt(&page, &truncated, Abort::InvalidPlan);
}

#[test]
fn revcity_padded_aspect_limit_is_inclusive_in_both_orientations() {
    let input = request(BOTH, [region(0, "unknown_line", FULL)]);
    for (width, height) in [(376, 1), (1, 376), (377, 1), (1, 377)] {
        let pixels = vec![0; (width * height) as usize];
        let page = Crop::new(width, height, &pixels).unwrap();
        let mut calls = Vec::new();
        let execution = page
            .preflight_page(&input)
            .unwrap()
            .execute(
                || true,
                |_| (),
                |step, engine, frame| {
                    assert_eq!(step, 0);
                    assert_eq!((frame.width, frame.height), (width + 24, height + 24));
                    calls.push(engine);
                    Ok(engine)
                },
            )
            .unwrap();
        let revcity = if width.max(height) == 376 {
            assert_eq!(calls, [AppleVision, Revcity]);
            Outcome::Attempted(Revcity)
        } else {
            assert_eq!(calls, [AppleVision]);
            Outcome::AspectLimit
        };
        assert_eq!(
            execution.outcomes(),
            [vec![Outcome::Attempted(AppleVision), revcity]]
        );
    }
}

#[test]
fn aspect_refusal_keeps_the_engine_and_crop_provenance_without_dispatch() {
    let page = Crop::new(377, 1, &[17; 377]).unwrap();
    let input = request(BOTH, [region(0, "cursive_line", FULL)]);
    let prepared = page.preflight_page(&input).unwrap();
    assert_eq!(prepared.plan().steps[0].engines, [Revcity]);
    let execution = prepared
        .execute::<_, ()>(
            || true,
            |frame| {
                let mut expected = vec![255; 401 * 25];
                expected[12 * 401 + 12..13 * 401 - 12].fill(17);
                assert_eq!(frame.pixels, expected);
                frame.bounds
            },
            |_, _, _| panic!("aspect refusal dispatched"),
        )
        .unwrap();
    assert_eq!(execution.metadata(), [Some([0, 0, 377, 1])]);
    assert_eq!(execution.outcomes(), [vec![Outcome::AspectLimit]]);
}

#[test]
fn staleness_or_callback_abort_discards_prior_results_and_stops_dispatch() {
    let page = Crop::new(2, 2, &[0; 4]).unwrap();
    let input = request(BOTH, (0..3).map(|i| region(i, "print", FULL)));
    for stale in [true, false] {
        let current = Cell::new(true);
        let mut calls = Vec::new();
        let result = page.preflight_page(&input).unwrap().execute(
            || current.get(),
            |_| (),
            |step, _, _| {
                calls.push(step);
                match (step, stale) {
                    (0, _) => Ok("first"),
                    (1, true) => {
                        current.set(false);
                        Ok("stale")
                    }
                    (1, false) => Err(Abort::InvalidCrop),
                    _ => panic!("dispatch continued after abort"),
                }
            },
        );
        assert_eq!(calls, [0, 1]);
        let expected = if stale {
            Abort::Stale
        } else {
            Abort::InvalidCrop
        };
        assert_eq!(result.err(), Some(expected));
    }
}

#[test]
fn stale_pages_are_rejected_with_or_without_a_scheduled_callback() {
    let page = Crop::new(2, 2, &[0; 4]).unwrap();
    for kind in ["print", "non_text"] {
        let input = request(BOTH, [region(0, kind, FULL)]);
        let result = page.preflight_page(&input).unwrap().execute::<(), ()>(
            || false,
            |_| panic!("stale frame"),
            |_, _, _| panic!("stale dispatch"),
        );
        assert_eq!(result.err(), Some(Abort::Stale));
    }
}
