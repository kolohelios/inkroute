#![cfg(feature = "local-recognition")]

use std::path::PathBuf;

use inkroute::{
    authorization::{DraftGrant, DraftOptions, RevCity},
    draft::Mode,
    execution::Abort,
    layout::Rect,
    Crop,
};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

const PAGE: u32 = 7;

fn missing(name: &str) -> PathBuf {
    // A child of this source file cannot exist; no fake executable is needed.
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("tests/draft_report.rs")
        .join(name)
}

fn options(mode: Mode) -> DraftOptions {
    DraftOptions {
        page: PAGE,
        mode,
        paragraphs: false,
        field_pairs: false,
        side_fields: false,
        allow_missing_value: false,
        deskew: false,
        recognizer: missing("recognizer"),
        vision: None,
        revcity: None,
    }
}

fn revcity() -> RevCity {
    RevCity {
        worker: missing("runtime/inkroute-revcity"),
        pin: "ab".repeat(32),
        python: missing("python"),
        verifier: missing("verifier.py"),
    }
}

fn raster(w: u32, h: u32, boxes: &[Rect]) -> Vec<u8> {
    let mut pixels = vec![255; (w * h) as usize];
    for &[x, y, width, height] in boxes {
        for row in y..y + height {
            let start = (row * w + x) as usize;
            pixels[start..start + width as usize].fill(40);
        }
    }
    pixels
}

fn digest(pixels: &[u8]) -> String {
    format!("{:x}", Sha256::digest(pixels))
}

fn report(crop: &Crop<'_>, opts: DraftOptions) -> Value {
    let bytes = DraftGrant::new(crop, opts)
        .unwrap()
        .execute_local()
        .unwrap();
    let body = bytes.strip_suffix(b"\n").expect("LF-terminated report");
    // These fixtures contain no recognized text or whitespace in string values.
    assert!(!body.iter().any(u8::is_ascii_whitespace));
    serde_json::from_str(std::str::from_utf8(body).unwrap()).unwrap()
}

fn manual_line() -> Value {
    json!({
        "id": "line-1", "region": {"id": "line-1", "kind": "print", "bbox": [1900, 2750, 4400, 375]},
        "origin": "detected", "pixel_bounds": [19, 22, 44, 3], "column": 1, "cell": null,
        "detection": "primary", "policy": "local-lines-v1", "action": "manual",
        "engines": [], "missing": ["apple_vision"], "status": "manual", "text": null, "attempts": []
    })
}

#[test]
fn layout_only_print_and_script_match_v1() {
    let pixels = raster(100, 80, &[[19, 22, 44, 3]]);
    let crop = Crop::new(100, 80, &pixels).unwrap();
    let mut expected = json!({
        "draft_version": 1, "page": PAGE, "width": 100, "height": 80,
        "page_sha256": digest(&pixels), "review_required": true, "baseline": "print-grid-v6",
        "layout_status": "Scanned", "reason": null, "detected": [[19, 22, 44, 3]],
        "uncovered": [[0, 0, 100, 22], [0, 22, 19, 3], [63, 22, 37, 3], [0, 25, 100, 55]],
        "faint": [], "gutter": null, "grid": null, "lines": [manual_line()]
    });
    assert_eq!(report(&crop, options(Mode::Print)), expected);

    expected["baseline"] = json!("script-slant-v2");
    let line = &mut expected["lines"][0];
    line["region"]["kind"] = json!("mixed");
    line["action"] = json!("segment");
    line["missing"] = json!([]);
    line["classification"] = json!({"kind": "unknown", "reason": "too_small", "slant": null});
    assert_eq!(report(&crop, options(Mode::Script)), expected);
}

#[test]
fn columns_and_faint_lines_keep_their_reading_order() {
    let mut pixels = raster(
        125,
        37,
        &[
            [8, 5, 37, 3],
            [13, 22, 27, 3],
            [75, 8, 34, 3],
            [81, 28, 40, 3],
        ],
    );
    for x in [83, 89, 95] {
        for y in 16..19 {
            pixels[y * 125 + x..y * 125 + x + 2].fill(177);
        }
    }
    let crop = Crop::new(125, 37, &pixels).unwrap();
    let value = report(&crop, options(Mode::Print));
    assert_eq!(value["gutter"], json!([45, 75]));
    assert_eq!(value["faint"], json!([[83, 16, 14, 3]]));
    let lines = value["lines"].as_array().unwrap();
    assert_eq!(lines.len(), 5);
    for (line, column) in lines.iter().zip([1, 1, 2, 2, 2]) {
        assert_eq!(line["column"], column);
    }
    assert_eq!(lines[3]["detection"], "faint");
    assert_eq!(lines[3]["pixel_bounds"], value["faint"][0]);
}

#[test]
fn grid_rows_keep_empty_cells_and_do_not_label_headings_or_footers() {
    let pixels = raster(
        131,
        87,
        &[
            [13, 11, 101, 2],
            [13, 42, 101, 2],
            [13, 73, 101, 2],
            [13, 11, 2, 64],
            [62, 11, 2, 64],
            [112, 11, 2, 64],
            // Keep heading and footer shorter than a candidate horizontal rule.
            [18, 4, 40, 3],
            [22, 30, 15, 3],
            [76, 20, 17, 3],
            [82, 52, 13, 3],
            [20, 80, 40, 3],
        ],
    );
    let crop = Crop::new(131, 87, &pixels).unwrap();
    let value = report(
        &crop,
        DraftOptions {
            paragraphs: true,
            field_pairs: true,
            side_fields: true,
            allow_missing_value: true,
            ..options(Mode::Print)
        },
    );
    assert_eq!(value["field_pairs"], json!([]));
    assert_eq!(value["side_fields"], json!([]));
    assert_eq!(value["side_fields_version"], 2);
    assert_eq!(value.get("unpaired_label_line_id"), Some(&Value::Null));
    let cells = json!([null, [1, 1], [1, 2], [2, 2], null]);
    for key in ["lines", "paragraphs"] {
        let entries = value[key].as_array().unwrap();
        assert_eq!(entries.len(), 5);
        for (i, entry) in entries.iter().enumerate() {
            assert_eq!(entry["column"], 1);
            assert_eq!(entry["cell"], cells[i]);
        }
    }
}

#[test]
fn field_pairs_need_independent_support_in_each_column() {
    let mut boxes = vec![
        [12, 10, 65, 10],
        [22, 30, 78, 10],
        [162, 10, 65, 10],
        [172, 30, 78, 10],
    ];
    let opts = || DraftOptions {
        field_pairs: true,
        ..options(Mode::Print)
    };
    for count in 0..=2 {
        let pixels = raster(280, 160, &boxes);
        let crop = Crop::new(280, 160, &pixels).unwrap();
        let value = report(&crop, opts());
        assert!(!value["gutter"].is_null());
        let pairs = value["field_pairs"].as_array().unwrap();
        assert_eq!(pairs.len(), count * 2);
        for (i, pair) in pairs.iter().enumerate() {
            assert_eq!(pair["column"], i / 2 + 1);
            assert_eq!(pair["id"], format!("field-{}", i + 1));
            assert_eq!(pair["label_line_id"], format!("line-{}", 2 * i + 1));
            assert_eq!(pair["value_line_id"], format!("line-{}", 2 * i + 2));
        }
        if count < 2 {
            let x = 12 + 150 * count as u32;
            boxes.extend([[x, 76, 65, 10], [x + 10, 96, 78, 10]]);
        }
    }
}

#[test]
fn paragraphs_are_opt_in_and_do_not_change_lines() {
    let pixels = raster(
        100,
        80,
        &[[19, 22, 44, 3], [19, 27, 40, 3], [19, 50, 44, 3]],
    );
    let crop = Crop::new(100, 80, &pixels).unwrap();
    let mut expected = report(&crop, options(Mode::Print));
    assert!(expected.get("paragraphs").is_none() && expected.get("paragraphs_version").is_none());
    expected["paragraphs_version"] = json!(1);
    expected["paragraphs"] = json!([
        {"id": "paragraph-1", "line_ids": ["line-1", "line-2"], "pixel_bounds": [19, 22, 44, 8],
         "column": 1, "cell": null, "start_reason": "page_start", "text": null},
        {"id": "paragraph-2", "line_ids": ["line-3"], "pixel_bounds": [19, 50, 44, 3],
         "column": 1, "cell": null, "start_reason": "vertical_gap", "text": null}
    ]);
    let opts = DraftOptions {
        paragraphs: true,
        ..options(Mode::Print)
    };
    assert_eq!(report(&crop, opts), expected);
}

#[test]
fn deskew_wraps_corrected_v1_in_source_v2() {
    let mut pixels = vec![255; 101 * 100];
    for x in 8..93 {
        for y in [20, 45, 70] {
            for dy in 0..3 {
                pixels[(y + dy + (x + 5) / 10) * 101 + x] = 40;
            }
        }
    }
    let crop = Crop::new(101, 100, &pixels).unwrap();
    let detected = [[8, 30, 85, 3], [8, 55, 85, 3], [8, 80, 85, 3]];
    let corrected = raster(101, 110, &detected);
    let upright = Crop::new(101, 110, &corrected).unwrap();
    let opts = || DraftOptions {
        paragraphs: true,
        ..options(Mode::Print)
    };
    let inner = report(&upright, opts());
    assert_eq!(inner["detected"], json!(detected));
    assert_eq!(inner["page_sha256"], json!(digest(&corrected)));
    assert_eq!(inner["paragraphs_version"], json!(1));
    assert_eq!(
        report(
            &crop,
            DraftOptions {
                deskew: true,
                ..opts()
            }
        ),
        json!({
            "draft_version": 2, "baseline": "deskew-v1", "review_required": true, "page": PAGE,
            "width": 101, "height": 100, "page_sha256": digest(&pixels),
            "transform": {"slope_per_mille": 100, "reason": "corrected"},
            "source_detected": [[8, 21, 85, 11], [8, 46, 85, 11], [8, 71, 85, 11]], "draft": inner
        })
    );
}

#[test]
fn blocked_reports_keep_layout_without_attempts() {
    for (shade, status, reason) in [(255, "Scanned", "no_lines"), (25, "Unsplit", "unsplit")] {
        let pixels = [shade; 67 * 19];
        let crop = Crop::new(67, 19, &pixels).unwrap();
        let opts = DraftOptions {
            paragraphs: true,
            ..options(Mode::Script)
        };
        let blocked = report(&crop, opts);
        assert_eq!(blocked["layout_status"], status);
        assert_eq!(blocked["reason"], reason);
        assert_eq!(blocked["uncovered"], json!([[0, 0, 67, 19]]));
        for key in ["detected", "lines", "paragraphs"] {
            assert_eq!(blocked[key], json!([]), "{key}");
        }
    }

    let boxes: Vec<_> = (0..17).map(|i| [11 + i % 2, 6 + i * 5, 23, 2]).collect();
    let pixels = raster(97, 181, &boxes);
    let crop = Crop::new(97, 181, &pixels).unwrap();
    let opts = DraftOptions {
        vision: Some(missing("vision")),
        revcity: Some(revcity()),
        ..options(Mode::Compare)
    };
    let blocked = report(&crop, opts);
    assert_eq!(blocked["baseline"], "compare-lines-v2");
    assert_eq!(blocked["layout_status"], "Scanned");
    assert_eq!(blocked["reason"], "attempt_limit");
    assert_eq!(blocked["detected"], json!(boxes));
    assert_eq!(blocked["lines"], json!([]));
}

#[test]
fn configured_but_missing_vision_is_unavailable_without_launching() {
    let pixels = raster(100, 80, &[[19, 22, 44, 3]]);
    let crop = Crop::new(100, 80, &pixels).unwrap();
    let opts = DraftOptions {
        vision: Some(missing("vision")),
        ..options(Mode::Print)
    };
    let mut line = manual_line();
    line["action"] = json!("recognize");
    line["engines"] = json!(["apple_vision"]);
    line["missing"] = json!([]);
    line["status"] = json!("unavailable");
    line["padding"] = json!(12);
    line["crop_sha256"] = json!(digest(&raster(68, 27, &[[12, 12, 44, 3]])));
    line["attempts"] = json!([{
        "engine": "apple_vision", "status": "unavailable", "text": null,
        "worker_sha256": null, "runtime_sha256": null
    }]);
    assert_eq!(report(&crop, opts)["lines"], json!([line]));
}

#[test]
fn invalid_options_are_rejected_even_for_a_blank_page() {
    let crop = Crop::new(67, 19, &[255; 67 * 19]).unwrap();
    let mut bad_pin = revcity();
    bad_pin.pin = "g".repeat(64);
    for opts in [
        DraftOptions {
            allow_missing_value: true,
            ..options(Mode::Print)
        },
        DraftOptions {
            page: 0,
            ..options(Mode::Print)
        },
        DraftOptions {
            recognizer: "relative".into(),
            ..options(Mode::Print)
        },
        DraftOptions {
            deskew: true,
            ..options(Mode::Script)
        },
        DraftOptions {
            revcity: Some(revcity()),
            ..options(Mode::Print)
        },
        DraftOptions {
            revcity: Some(bad_pin),
            ..options(Mode::Script)
        },
        DraftOptions {
            revcity: Some(revcity()),
            ..options(Mode::Compare)
        },
        DraftOptions {
            vision: Some(missing("vision")),
            ..options(Mode::Compare)
        },
    ] {
        assert_eq!(DraftGrant::new(&crop, opts).err(), Some(Abort::InvalidPlan));
    }
}

#[test]
fn early_revocation_withholds_even_a_blocked_report() {
    let crop = Crop::new(67, 19, &[255; 67 * 19]).unwrap();
    let grant = DraftGrant::new(&crop, options(Mode::Print)).unwrap();
    let revoker = grant.revoker();
    assert!(!revoker.revoked());
    revoker.clone().revoke();
    assert!(revoker.revoked());
    assert_eq!(grant.execute_local().unwrap_err(), Abort::Stale);
}
