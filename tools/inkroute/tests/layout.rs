use inkroute::layout::{Invalid, Layout, Line, Rect, Review, Status};
use inkroute::Crop;

const FULL: [u16; 4] = [0, 0, 10000, 10000];

fn page(rows: &[&str], layout: Layout, manual: &[Rect]) -> Review {
    let w = rows[0].len() as u32;
    let h = rows.len() as u32;
    let pixels: Vec<_> = rows
        .iter()
        .flat_map(|s| s.bytes())
        .map(|b| match b {
            b'#' => 127,
            b'.' => 255,
            b'?' => 128, // faint, missed by this detector
            _ => panic!("unexpected pixel"),
        })
        .collect();
    let review = Crop::new(w, h, &pixels)
        .unwrap()
        .segment([w, h], FULL, layout, manual)
        .unwrap();
    // Independently check the gap sweep pixel by pixel, including overlapping
    // manual regions. No missing or double-counted gap pixels are allowed.
    let gaps: Vec<_> = review.uncovered().collect();
    for y in 0..h {
        for x in 0..w {
            let inside = |&[a, b, c, d]: &Rect| (a..a + c).contains(&x) && (b..b + d).contains(&y);
            let covered =
                manual.iter().any(inside) || review.lines().iter().any(|l| inside(&l.bounds));
            assert_eq!(
                gaps.iter().filter(|r| inside(r)).count(),
                usize::from(!covered)
            );
        }
    }
    review
}

#[test]
fn maps_bands_to_inward_rounded_original_and_keeps_bottom_row() {
    let pixels = [
        255, 0, 255, 255, 0, 255, 0, 255, 255, 255, 255, 255, 255, 255, 255, 0,
    ];
    let crop = Crop::new(4, 4, &pixels).unwrap();
    // On an 11x11 original [1.1, 6.6) becomes [2, 6).
    let result = crop
        .segment([11, 11], [1000, 1000, 5000, 5000], Layout::Mixed, &[])
        .unwrap();
    assert_eq!(result.status, Status::Scanned);
    assert_eq!(
        result.lines(),
        [
            Line {
                bounds: [2, 2, 3, 2],
                cell: None
            },
            Line {
                bounds: [5, 5, 1, 1],
                cell: None
            }
        ]
    );
    assert_eq!(
        result.uncovered().collect::<Vec<_>>(),
        [[5, 2, 1, 2], [2, 4, 4, 1], [2, 5, 3, 1]]
    );
}

#[test]
fn splits_thick_rules_before_lines_and_keeps_empty_cells() {
    let review = page(
        &[
            "###########",
            "#.#..##...#",
            "#....##.#.#",
            "#.##.##...#",
            "###########",
            "#....##..?#",
            "#.#..##...#",
            "###########",
        ],
        Layout::RuledTable,
        &[],
    );
    assert_eq!(
        review.cells,
        [[1, 1, 4, 3], [7, 1, 3, 3], [1, 5, 4, 2], [7, 5, 3, 2]]
    );
    assert_eq!(
        review.lines(),
        [
            Line {
                bounds: [2, 1, 1, 1],
                cell: Some(0)
            },
            Line {
                bounds: [2, 3, 2, 1],
                cell: Some(0)
            },
            Line {
                bounds: [8, 2, 1, 1],
                cell: Some(1)
            },
            Line {
                bounds: [2, 6, 1, 1],
                cell: Some(2)
            },
        ]
    );
}

#[test]
fn offset_table_keeps_original_coordinates_when_manual_box_crosses_rule() {
    let mut pixels = [255; 45];
    for (i, pixel) in pixels.iter_mut().enumerate() {
        if matches!(i % 9, 0 | 4 | 8) || matches!(i / 9, 0 | 4) {
            *pixel = 0;
        }
    }
    // Two boxes on the first row of content, one on the last row.
    for index in [12, 14, 33] {
        pixels[index] = 0;
    }
    let manual = [[13, 21, 3, 1]];
    let review = Crop::new(9, 5, &pixels)
        .unwrap()
        .segment(
            [100, 100],
            [1000, 2000, 900, 500],
            Layout::RuledTable,
            &manual,
        )
        .unwrap();
    assert_eq!(review.cells, [[11, 21, 3, 3], [15, 21, 3, 3]]);
    assert_eq!(review.manual(), manual);
    assert_eq!(review.suppressed, 2);
    assert_eq!(
        review.lines(),
        [Line {
            bounds: [16, 23, 1, 1],
            cell: Some(1)
        }]
    );
}

#[test]
fn manual_overrides_preserve_order_overlap_and_missed_ink() {
    let manual = [[5, 2, 1, 1], [1, 0, 2, 1], [0, 0, 2, 1]];
    let review = page(&[".####.", "......", "..##.?"], Layout::Mixed, &manual);
    assert_eq!(review.manual(), manual);
    assert_eq!(review.suppressed, 1);
    assert_eq!(
        review.lines(),
        [Line {
            bounds: [2, 2, 2, 1],
            cell: None
        }]
    );
    assert!(review.uncovered().any(|r| r == [3, 0, 3, 1]));
}

#[test]
fn ambiguous_inputs_never_fall_back_to_the_parent() {
    for (layout, status) in [
        (Layout::Mixed, Status::Unsplit),
        (Layout::RuledTable, Status::UnresolvedGrid),
    ] {
        let review = page(&["###", "#.#", "###"], layout, &[]);
        assert_eq!(review.status, status);
        assert!(review.lines().is_empty());
        assert_eq!(review.uncovered().collect::<Vec<_>>(), [[0, 0, 3, 3]]);
    }
    let blank = page(&["...", "???"], Layout::Mixed, &[]);
    assert_eq!(blank.uncovered().collect::<Vec<_>>(), [[0, 0, 3, 2]]);
    let broken = page(&["##.##", "#.#.#", "#####"], Layout::RuledTable, &[]);
    assert_eq!(broken.status, Status::UnresolvedGrid);
}

#[test]
fn caps_discard_detector_prefix_but_not_manual_work() {
    let pixels = [0, 255].repeat(512);
    let crop = Crop::new(1, 1024, &pixels).unwrap();
    let run = |manual: &[Rect]| {
        crop.segment([1, 1024], FULL, Layout::Mixed, manual)
            .unwrap()
    };
    assert_eq!(run(&[]).lines().len(), 512);
    let manual = [[0, 1, 1, 1]];
    let review = run(&manual);
    assert_eq!(review.status, Status::LimitReached);
    assert_eq!(review.manual(), manual);
    assert!(review.lines().is_empty());
    let grid: Vec<_> = (0..47 * 47)
        .map(|i| {
            if i % 47 % 2 == 0 || i / 47 % 2 == 0 {
                0
            } else {
                255
            }
        })
        .collect();
    let review = Crop::new(47, 47, &grid)
        .unwrap()
        .segment([47, 47], FULL, Layout::RuledTable, &[])
        .unwrap();
    assert_eq!(review.status, Status::LimitReached);
    assert!(review.cells.is_empty());
}

#[test]
fn rejects_mismatched_scopes_and_invalid_overrides_atomically() {
    let crop = Crop::new(2, 2, &[255; 4]).unwrap();
    assert_eq!(
        crop.segment([3, 2], FULL, Layout::Mixed, &[]),
        Err(Invalid::Scope)
    );
    for bad in [[1, 0, 0, 1], [0, 1, 1, 2], [u32::MAX, 0, 1, 1]] {
        assert_eq!(
            crop.segment([2, 2], FULL, Layout::Mixed, &[bad]),
            Err(Invalid::Manual)
        );
    }
    assert_eq!(
        crop.segment([2, 2], FULL, Layout::Mixed, &[[0, 0, 1, 1]; 513]),
        Err(Invalid::Manual)
    );
}
