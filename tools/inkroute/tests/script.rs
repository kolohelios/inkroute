use inkroute::script::{Classification, Kind, Reason};
use inkroute::{Crop, Failure};
use serde_json::json;

const WIDTH: u32 = 214;
const HEIGHT: u32 = 50;
const PAPER: u8 = 249;
const INK: u8 = 33;

// Slopes are horizontal pixels per 100 rows, positive down and to the right.
fn strokes(slopes: &[i32], height: u32, paper: u8, ink: u8) -> Vec<u8> {
    let mut pixels = vec![paper; (WIDTH * height) as usize];
    let stem_height = height as i32 - 6;
    for (i, &slope) in slopes.iter().enumerate() {
        let i = i as i32;
        for dy in i % 3..stem_height - i % 4 {
            let shift =
                (f64::from(slope * (dy - stem_height / 2)) / 100.0).round_ties_even() as i32;
            let x = 31 + 35 * i + shift;
            let start = ((3 + dy) * WIDTH as i32 + x) as usize;
            pixels[start..start + 3].fill(ink);
        }
    }
    pixels
}

fn classify(width: u32, height: u32, pixels: &[u8]) -> Classification {
    Crop::new(width, height, pixels).unwrap().classify_script()
}

fn unknown(reason: Reason) -> Classification {
    Classification {
        kind: Kind::Unknown,
        reason,
        slant: None,
    }
}

#[test]
fn repeated_stems_distinguish_upright_and_both_signs() {
    for (slope, kind, reason) in [
        (0, Kind::Print, Reason::UprightStrokes),
        (35, Kind::CursiveLine, Reason::InclinedStrokes),
        (-40, Kind::CursiveLine, Reason::InclinedStrokes),
        (100, Kind::CursiveLine, Reason::InclinedStrokes),
    ] {
        let pixels = strokes(&[slope; 5], HEIGHT, PAPER, INK);
        let result = classify(WIDTH, HEIGHT, &pixels);
        assert_eq!(result.kind, kind, "slope {slope}");
        assert_eq!(result.reason, reason, "slope {slope}");
        assert!((result.slant.unwrap() - slope).abs() <= 5, "{result:?}");
    }
}

#[test]
fn contrast_threshold_is_relative_to_paper() {
    for ink in [210, 214] {
        let pixels = strokes(&[-30; 5], HEIGHT, 217, ink);
        let result = classify(WIDTH, HEIGHT, &pixels);
        assert_eq!(result.kind, Kind::CursiveLine, "ink {ink}");
        assert_eq!(result.reason, Reason::InclinedStrokes, "ink {ink}");
        assert!((result.slant.unwrap() + 30).abs() <= 5, "{result:?}");
    }
    // Two levels below paper is not enough; three is.
    let pixels = strokes(&[-30; 5], HEIGHT, 217, 215);
    assert_eq!(
        classify(WIDTH, HEIGHT, &pixels),
        unknown(Reason::InsufficientInk)
    );
}

#[test]
fn slant_cutoffs_keep_uncertain_estimates() {
    // Longer stems resolve the 5 and 10 slopes from one another.
    for (slope, height, kind, reason) in [
        (5, 106, Kind::Unknown, Reason::UncertainSlant),
        (10, 106, Kind::CursiveLine, Reason::InclinedStrokes),
        (125, HEIGHT, Kind::Unknown, Reason::UncertainSlant),
    ] {
        let pixels = strokes(&[slope; 5], height, PAPER, INK);
        assert_eq!(
            classify(WIDTH, height, &pixels),
            Classification {
                kind,
                reason,
                slant: Some(slope),
            },
            "slope {slope}"
        );
    }
}

#[test]
fn trimming_blank_rows_preserves_the_line_result() {
    let pixels = strokes(&[25; 5], HEIGHT, PAPER, INK);
    let padded = classify(WIDTH, HEIGHT, &pixels);
    assert_eq!(padded.kind, Kind::CursiveLine);

    let width = WIDTH as usize;
    let tight = &pixels[3 * width..(HEIGHT as usize - 3) * width];
    assert_eq!(classify(WIDTH, HEIGHT - 6, tight), padded);
}

#[test]
fn blank_single_stem_and_competing_angles_abstain_for_distinct_reasons() {
    for (slopes, reason) in [
        (&[][..], Reason::InsufficientInk),
        (&[35][..], Reason::FewStrokes),
        (&[35, -35, 35, -35][..], Reason::AmbiguousSlant),
    ] {
        let pixels = strokes(slopes, HEIGHT, PAPER, INK);
        assert_eq!(
            classify(WIDTH, HEIGHT, &pixels),
            unknown(reason),
            "{slopes:?}"
        );
    }
}

#[test]
fn deterministic_speckles_and_a_horizontal_rule_are_not_stems() {
    let mut state = 13_u32;
    let noise: Vec<u8> = (0..WIDTH * HEIGHT)
        .map(|_| {
            state = state.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
            if (state >> 16).is_multiple_of(13) {
                37
            } else {
                247
            }
        })
        .collect();
    assert_eq!(
        classify(WIDTH, HEIGHT, &noise),
        unknown(Reason::WeakStrokes)
    );

    let mut rule = vec![255; (WIDTH * HEIGHT) as usize];
    rule[(13 * WIDTH) as usize..(15 * WIDTH) as usize].fill(0);
    assert_eq!(
        classify(WIDTH, HEIGHT, &rule),
        unknown(Reason::InsufficientInk)
    );
}

#[test]
fn minimum_dimensions_and_tall_strip_cutoff() {
    for (width, height, reason) in [
        (7, 9, Reason::TooSmall),
        (8, 8, Reason::TooSmall),
        (8, 9, Reason::InsufficientInk),
        (8, 32, Reason::InsufficientInk),
        (8, 33, Reason::UnsupportedSize),
    ] {
        let pixels = vec![PAPER; (width * height) as usize];
        assert_eq!(
            classify(width, height, &pixels),
            unknown(reason),
            "{width}x{height}"
        );
    }
}

#[test]
fn malformed_crop_buffers_are_rejected_before_classification() {
    for (width, height, pixels) in [
        (0, HEIGHT, &[][..]),
        (WIDTH, 0, &[][..]),
        (WIDTH, HEIGHT, &[255][..]),
        (1, 1, &[255, 255][..]),
        (u32::MAX, u32::MAX, &[255][..]),
    ] {
        assert!(matches!(
            Crop::new(width, height, pixels),
            Err(Failure::InvalidCrop)
        ));
    }
}

#[test]
fn exact_pixel_budget_is_classifiable_but_larger_crops_are_rejected() {
    const SIDE: u32 = 2048;
    let mut row = vec![255; SIDE as usize];
    for band in row.chunks_mut(50) {
        band[..22].fill(32);
    }
    let pixels = row.repeat(SIDE as usize + 1);
    assert_eq!(
        classify(SIDE, SIDE, &pixels[..(SIDE * SIDE) as usize]),
        Classification {
            kind: Kind::Print,
            reason: Reason::UprightStrokes,
            slant: Some(0),
        }
    );
    assert!(matches!(
        Crop::new(SIDE, SIDE + 1, &pixels),
        Err(Failure::InvalidCrop)
    ));
}

#[test]
fn serialized_results_use_snake_case_and_nullable_slant() {
    let inclined = strokes(&[-30; 5], HEIGHT, PAPER, INK);
    let result = classify(WIDTH, HEIGHT, &inclined);
    assert!(result.slant.is_some());
    assert_eq!(
        serde_json::to_value(result).unwrap(),
        json!({"kind": "cursive_line", "reason": "inclined_strokes", "slant": result.slant})
    );

    let blank = vec![PAPER; (WIDTH * HEIGHT) as usize];
    assert_eq!(
        serde_json::to_value(classify(WIDTH, HEIGHT, &blank)).unwrap(),
        json!({"kind": "unknown", "reason": "insufficient_ink", "slant": null})
    );
}
