use std::{borrow::Cow, iter, ptr};

use inkroute::{
    deskew::{source_bounds, Reason},
    Crop,
};

const WHITE: u8 = 255;

// Floor after adding half a pixel, including for negative slopes.
fn rise(slope: i32, x: u32) -> i32 {
    (slope * x as i32 + 500).div_euclid(1000)
}

fn shift(slope: i32, width: u32, x: u32) -> u32 {
    (rise(slope, width - 1).max(0) - rise(slope, x)) as u32
}

fn page(width: u32, height: u32, bands: &[(i32, i32)], markers: bool) -> Vec<u8> {
    let mut pixels = vec![WHITE; (width * height) as usize];
    for (i, &(baseline, slope)) in bands.iter().enumerate() {
        let i = i as u32;
        for x in 8..width - 8 {
            if (x + i * 7) % 23 < 6 {
                continue;
            }
            let bottom = baseline + rise(slope, x) + i32::from((x + i * 11) % 39 < 5);
            for y in bottom - ((x / 5 + i) % 4) as i32..=bottom {
                pixels[(y as u32 * width + x) as usize] = 20 + ((x + y as u32) % 128) as u8;
            }
        }
    }
    if markers {
        let corners = [0, width - 1, width * (height - 1), width * height - 1];
        for (pos, shade) in corners.into_iter().zip(231..=234) {
            pixels[pos as usize] = shade;
        }
    }
    pixels
}

fn assert_unchanged(width: u32, height: u32, pixels: &[u8], reason: Reason) {
    let crop = Crop::new(width, height, pixels).unwrap();
    let result = crop.deskew().unwrap();
    assert_eq!(
        (result.height, result.slope, result.reason),
        (height, 0, reason)
    );
    assert!(matches!(result.pixels, Cow::Borrowed(actual) if ptr::eq(actual, pixels)));
}

#[test]
fn corrects_both_signs_without_losing_or_interpolating_pixels() {
    let (width, height) = (337, 181);
    for slope in [-120, -104, -35, 35, 104, 120] {
        let pixels = page(width, height, &[47, 72, 98, 137].map(|y| (y, slope)), true);
        let crop = Crop::new(width, height, &pixels).unwrap();
        let result = crop.deskew().unwrap();
        assert_eq!(result.reason, Reason::Corrected, "input slope {slope}");
        let fitted = result.slope;
        assert!(
            fitted.abs_diff(slope) <= 3,
            "input slope {slope}, fitted {fitted}"
        );
        assert!(fitted.unsigned_abs() <= 120);
        let extra = rise(fitted, width - 1).unsigned_abs();
        assert_eq!(result.height, height + extra);
        assert_eq!(result.pixels.len(), (width * result.height) as usize);
        for x in 0..width {
            let lead = shift(fitted, width, x);
            let column = |raster: &[u8]| {
                raster[x as usize..]
                    .iter()
                    .step_by(width as usize)
                    .copied()
                    .collect::<Vec<_>>()
            };
            let expected: Vec<_> = iter::repeat_n(WHITE, lead as usize)
                .chain(column(&pixels))
                .chain(iter::repeat_n(WHITE, (extra - lead) as usize))
                .collect();
            assert_eq!(
                column(&result.pixels),
                expected,
                "slope {fitted}, column {x}"
            );
        }
        let replay = crop.deskew().unwrap();
        assert_eq!(
            (replay.height, replay.slope, replay.reason),
            (result.height, fitted, result.reason)
        );
        assert_eq!(replay.pixels, result.pixels);
    }
}

#[test]
fn tied_fits_prefer_the_smaller_magnitude() {
    let (width, height) = (101, 100);
    // These adjacent slopes quantize identically across the page.
    for (drawn, expected, tied) in [(-100, -99, -100), (100, 100, 101)] {
        let mut pixels = vec![WHITE; (width * height) as usize];
        for x in 0..width {
            assert_eq!(rise(expected, x), rise(tied, x));
            for baseline in [25, 50, 75] {
                let y = (baseline + rise(drawn, x)) as u32;
                pixels[(y * width + x) as usize] = 40;
            }
        }
        let crop = Crop::new(width, height, &pixels).unwrap();
        let result = crop.deskew().unwrap();
        assert_eq!((result.reason, result.slope), (Reason::Corrected, expected));
    }
}

#[test]
fn upright_and_weak_evidence_leave_the_original_borrowed() {
    use Reason::{InsufficientEvidence, NoSkew};

    let (w, h) = (310, 190);
    let cases = [
        (vec![WHITE; (w * h) as usize], InsufficientEvidence),
        (vec![0; (w * h) as usize], InsufficientEvidence),
        (page(w, h, &[(30, 0), (60, 0), (90, 0)], false), NoSkew),
        (page(w, h, &[(60, -60)], false), InsufficientEvidence),
        (
            page(w, h, &[(60, -60), (100, -60)], false),
            InsufficientEvidence,
        ),
        (
            page(w, h, &[(45, 65), (80, 65), (120, -65), (160, -65)], false),
            InsufficientEvidence,
        ),
    ];
    for (pixels, reason) in cases {
        assert_unchanged(w, h, &pixels, reason);
    }
}

fn enumerated_bounds(
    [x, y, w, h]: [u32; 4],
    width: u32,
    height: u32,
    slope: i32,
) -> Option<[u32; 4]> {
    let mut points = (x..x + w).flat_map(|col| {
        (0..height).filter_map(move |row| {
            (y..y + h)
                .contains(&(row + shift(slope, width, col)))
                .then_some((col, row))
        })
    });
    let (col, row) = points.next()?;
    let [left, top, right, bottom] = points.fold([col, row, col, row], |[l, t, r, b], (x, y)| {
        [l.min(x), t.min(y), r.max(x), b.max(y)]
    });
    Some([left, top, right - left + 1, bottom - top + 1])
}

#[test]
fn source_bounds_are_tight_by_pixel_enumeration() {
    let (width, height) = (31, 9);
    for slope in [-120, -100, 0, 100, 120] {
        let output_height = height + rise(slope, width - 1).unsigned_abs();
        for (x, w) in [(0, width), (0, 3), (3, 7), (27, 4)] {
            for y in 0..output_height {
                for h in [1, 4.min(output_height - y)] {
                    let rect = [x, y, w, h];
                    assert_eq!(
                        source_bounds(rect, width, height, slope),
                        enumerated_bounds(rect, width, height, slope),
                        "slope {slope}, box {rect:?}"
                    );
                }
            }
        }
    }
}

#[test]
fn source_bounds_reject_invalid_inputs_and_overflow() {
    for rect in [
        [0, 0, 0, 1],
        [0, 0, 1, 0],
        [31, 0, 1, 1],
        [30, 0, 2, 1],
        [0, 9, 1, 1],
        [1, 0, u32::MAX, 1],
        [0, 1, 1, u32::MAX],
    ] {
        assert_eq!(source_bounds(rect, 31, 9, 0), None, "box {rect:?}");
    }
    let rect = [0, 0, 1, 1];
    for slope in [-121, 121, i32::MIN, i32::MAX] {
        assert_eq!(source_bounds(rect, 31, 9, slope), None, "slope {slope}");
    }
    for (w, h) in [
        (0, 9),
        (31, 0),
        (10_001, 1),
        (1, 10_001),
        (u32::MAX, u32::MAX),
    ] {
        assert_eq!(source_bounds(rect, w, h, 0), None, "dimensions {w}x{h}");
    }
}

#[test]
fn busy_raster_abstains_at_the_sample_cap() {
    let mut pixels = vec![WHITE; 256 * 600];
    for pair in pixels.chunks_exact_mut(2 * 256) {
        pair[..256].fill(0);
    }
    assert_unchanged(256, 600, &pixels, Reason::InsufficientEvidence);
}

#[test]
fn deskew_rejects_dimensions_over_the_cap() {
    let pixels = vec![WHITE; 10_001];
    for (w, h) in [(10_001, 1), (1, 10_001)] {
        assert!(
            Crop::new(w, h, &pixels).unwrap().deskew().is_err(),
            "dimensions {w}x{h}"
        );
    }
}

#[test]
fn output_caps_abstain_but_allow_exact_height_limit() {
    let bands = [44, 88, 132, 176].map(|y| (y, 105));
    // The first output would exceed the height cap; the second, the area cap.
    for (w, h) in [(257, 9980), (2048, 2048)] {
        assert_unchanged(w, h, &page(w, h, &bands, false), Reason::SizeLimit);
    }
    let pixels = page(400, 9958, &bands, false);
    let crop = Crop::new(400, 9958, &pixels).unwrap();
    let result = crop.deskew().unwrap();
    assert_eq!(
        (result.height, result.slope, result.reason),
        (10_000, 105, Reason::Corrected)
    );
    assert_eq!(result.pixels.len(), 4_000_000);
}
