use inkroute::draft::{Mode, PreparedDraft, Reason, RegionKind};
use inkroute::layout::{Rect, Status};
use inkroute::{pixel_bounds, script, Crop};

struct Page {
    size: [u32; 2],
    pixels: Vec<u8>,
}

impl Page {
    fn new(w: u32, h: u32) -> Self {
        Self {
            size: [w, h],
            pixels: vec![255; (w * h) as usize],
        }
    }

    fn fill(&mut self, [x, y, w, h]: Rect, shade: u8) {
        for row in y..y + h {
            let start = (row * self.size[0] + x) as usize;
            self.pixels[start..start + w as usize].fill(shade);
        }
    }

    fn prepare(&self, mode: Mode) -> PreparedDraft {
        let [w, h] = self.size;
        Crop::new(w, h, &self.pixels)
            .unwrap()
            .prepare_draft(mode)
            .unwrap()
    }

    fn classify(&self, [x, y, w, h]: Rect) -> script::Classification {
        let mut tight = Vec::new();
        for row in y..y + h {
            let start = (row * self.size[0] + x) as usize;
            tight.extend_from_slice(&self.pixels[start..start + w as usize]);
        }
        Crop::new(w, h, &tight).unwrap().classify_script()
    }

    fn assert_regions(&self, draft: &PreparedDraft, lines: &[Rect], kinds: &[RegionKind]) {
        assert_eq!(draft.layout.status, Status::Scanned);
        assert_eq!(draft.reason, None);
        assert_eq!(draft.layout.lines, lines);
        assert_eq!(draft.regions.len(), lines.len());
        assert_eq!(kinds.len(), lines.len());
        for (i, ((region, &line), kind)) in draft.regions.iter().zip(lines).zip(kinds).enumerate() {
            assert_eq!(region.id, format!("line-{}", i + 1));
            assert_eq!(region.origin, "detected");
            assert_eq!(&region.kind, kind);
            assert_eq!(pixel_bounds(self.size, region.bbox), Some(line));
        }
    }

    fn assert_cover(&self, draft: &PreparedDraft) {
        let [width, height] = self.size;
        // Check the partition without requiring a particular tiling of the gaps.
        let mut spans = Vec::new();
        for y in 0..height {
            spans.clear();
            for &[x, top, w, h] in draft.layout.lines.iter().chain(&draft.layout.uncovered) {
                assert!(w > 0 && h > 0 && x + w <= width && top + h <= height);
                if (top..top + h).contains(&y) {
                    spans.push((x, x + w));
                }
            }
            spans.sort_unstable();
            let mut end = 0;
            for &(left, right) in &spans {
                assert_eq!(left, end, "gap or overlap on row {y}");
                end = right;
            }
            assert_eq!(end, width, "gap at right edge on row {y}");
        }
    }

    fn assert_abstains(&self, mode: Mode, status: Status, reason: Reason) {
        let [w, h] = self.size;
        let draft = self.prepare(mode);
        assert_eq!(draft.layout.status, status);
        assert_eq!(draft.reason, Some(reason));
        assert!(draft.layout.lines.is_empty());
        assert!(draft.layout.faint.is_empty());
        assert!(draft.layout.gutter.is_none());
        assert!(draft.layout.grid.is_none());
        assert_eq!(draft.layout.uncovered, [[0, 0, w, h]]);
        assert!(draft.regions.is_empty());
        assert!(draft.classifications.is_empty());
    }
}

#[test]
fn regions_keep_detector_order_and_round_trip_on_even_and_odd_pages() {
    for ([w, h], expected_bboxes) in [
        (
            [100, 80],
            [
                [700, 0, 3600, 500],
                [1900, 2750, 4400, 375],
                [7600, 9375, 2400, 625],
            ],
        ),
        (
            [103, 79],
            [
                [679, 0, 3496, 507],
                [1844, 2784, 4273, 381],
                [7669, 9367, 2331, 633],
            ],
        ),
    ] {
        let mut page = Page::new(w, h);
        let lines = [[7, 0, 36, 4], [19, 22, 44, 3], [w - 24, h - 5, 24, 5]];
        for &line in lines.iter().rev() {
            page.fill(line, 36);
        }
        for (mode, kind, baseline) in [
            (Mode::Print, RegionKind::Print, "print-grid-v6"),
            (Mode::Compare, RegionKind::UnknownLine, "compare-lines-v2"),
        ] {
            let draft = page.prepare(mode);
            assert_eq!(draft.baseline, baseline);
            page.assert_regions(&draft, &lines, &[kind; 3]);
            for (region, bbox) in draft.regions.iter().zip(expected_bboxes) {
                assert_eq!(region.bbox, bbox);
            }
            assert!(draft.classifications.is_empty());
            page.assert_cover(&draft);
        }
    }
}

#[test]
fn attempt_budgets_are_inclusive_and_block_without_losing_layout() {
    for (mode, limit, kind) in [
        (Mode::Compare, 16, RegionKind::UnknownLine),
        (Mode::Print, 32, RegionKind::Print),
        (Mode::Script, 32, RegionKind::Mixed),
    ] {
        let mut page = Page::new(97, 181);
        let lines: Vec<_> = (0..limit + 1)
            .map(|i| [11 + i % 2, 6 + i * 5, 23, 2])
            .collect();
        let (last, allowed) = lines.split_last().unwrap();
        for &line in allowed {
            page.fill(line, 37);
        }
        let draft = page.prepare(mode);
        page.assert_regions(&draft, allowed, &vec![kind; allowed.len()]);
        if kind == RegionKind::Mixed {
            assert_eq!(draft.classifications.len(), allowed.len());
            assert!(draft
                .classifications
                .iter()
                .all(|label| label.reason == script::Reason::TooSmall));
        } else {
            assert!(draft.classifications.is_empty());
        }

        page.fill(*last, 37);
        let draft = page.prepare(mode);
        assert_eq!(draft.reason, Some(Reason::AttemptLimit));
        assert_eq!(draft.layout.status, Status::Scanned);
        assert_eq!(draft.layout.lines, lines);
        assert!(draft.regions.is_empty());
        assert!(draft.classifications.is_empty());
        page.assert_cover(&draft);
    }
}

#[test]
fn blank_and_incomplete_scans_emit_no_regions_or_labels() {
    let mut page = Page::new(67, 19);
    for mode in [Mode::Print, Mode::Script, Mode::Compare] {
        page.assert_abstains(mode, Status::Scanned, Reason::NoLines);
    }
    page.fill([0, 0, 67, 19], 25);
    page.assert_abstains(Mode::Script, Status::Unsplit, Reason::Unsplit);

    let mut page = Page::new(71, 2061);
    for i in 0..513 {
        page.fill([8, 4 + i * 4, 19, 2], 25);
    }
    page.assert_abstains(Mode::Script, Status::LimitReached, Reason::LayoutLimit);
}

#[test]
fn script_labels_match_exact_unpadded_lines_and_drive_region_kind() {
    let mut page = Page::new(137, 179);
    let lines = [[17, 8, 66, 54], [19, 75, 92, 54], [27, 150, 6, 6]];
    for dy in 0..54 {
        for i in 0..5 {
            page.fill([17 + i * 16, 8 + dy, 2, 1], 29);
            page.fill([19 + i * 16 + dy / 2, 75 + dy, 2, 1], 29);
        }
    }
    page.fill(lines[2], 29);
    let expected = lines.map(|line| page.classify(line));
    assert_eq!(
        expected.map(|label| label.kind),
        [
            script::Kind::Print,
            script::Kind::CursiveLine,
            script::Kind::Unknown
        ]
    );
    // White recognition padding would change this short line's diagnostic.
    assert_eq!(expected[2].reason, script::Reason::TooSmall);
    assert_eq!(
        page.classify([15, 138, 30, 30]).reason,
        script::Reason::InsufficientInk
    );

    let draft = page.prepare(Mode::Script);
    assert_eq!(draft.baseline, "script-slant-v2");
    page.assert_regions(
        &draft,
        &lines,
        &[
            RegionKind::Print,
            RegionKind::CursiveLine,
            RegionKind::Mixed,
        ],
    );
    assert_eq!(draft.classifications, expected);
}

#[test]
fn crop_limit_counts_padding_and_blocks_even_an_eligible_first_line() {
    let mut page = Page::new(2048, 2048);
    // The large line fits the pixel budget without padding, but 2064×2044 does not.
    let lines = [[17, 4, 23, 3], [4, 18, 2040, 2020]];
    for line in lines {
        page.fill(line, 31);
    }
    let draft = page.prepare(Mode::Script);
    assert_eq!(draft.reason, Some(Reason::CropLimit));
    assert_eq!(draft.layout.status, Status::Scanned);
    assert_eq!(draft.layout.lines, lines);
    assert!(draft.regions.is_empty());
    assert!(draft.classifications.is_empty());
    page.assert_cover(&draft);
}

#[test]
fn columns_keep_faint_geometry_and_left_then_right_region_order() {
    let mut page = Page::new(125, 37);
    let [left_top, left_bottom, right_top, right_bottom] = [
        [8, 5, 37, 3],
        [13, 22, 27, 3],
        [75, 8, 34, 3],
        [81, 28, 40, 3],
    ];
    for line in [left_top, left_bottom, right_top, right_bottom] {
        page.fill(line, 33);
    }
    for x in [83, 89, 95] {
        page.fill([x, 16, 2, 3], 177);
    }
    let faint = [83, 16, 14, 3];
    let draft = page.prepare(Mode::Compare);
    page.assert_regions(
        &draft,
        &[left_top, left_bottom, right_top, faint, right_bottom],
        &[RegionKind::UnknownLine; 5],
    );
    assert_eq!(draft.layout.gutter, Some([45, 75]));
    assert_eq!(draft.layout.faint, [faint]);
    assert!(draft.layout.grid.is_none());
    page.assert_cover(&draft);

    page.fill(right_bottom, 255);
    page.assert_abstains(
        Mode::Compare,
        Status::UnresolvedColumns,
        Reason::UnresolvedColumns,
    );
}

#[test]
fn gap_cap_is_inclusive_and_overflow_discards_the_entire_layout() {
    // Each set of n staggered, overlapping-height lines adds n² + 2n gaps
    // to the initial blank span. 1 + 14 * 288 + 63 = 4096.
    let mut page = Page::new(801, 751);
    for col in 0..=16 {
        page.fill([col * 50, 0, 1, 751], 180);
    }
    for row in 0..=15 {
        page.fill([0, row * 50, 801, 1], 180);
    }
    for row in 0..15 {
        for col in 0..if row == 14 { 7 } else { 16 } {
            page.fill([col * 50 + 5, row * 50 + 5 + col, 28, 20], 32);
        }
    }
    let draft = page.prepare(Mode::Print);
    assert_eq!(draft.layout.uncovered.len(), 4096);
    assert_eq!(draft.reason, Some(Reason::AttemptLimit));
    assert_eq!(draft.layout.lines.len(), 231);
    page.fill([355, 712, 28, 20], 32);
    page.assert_abstains(Mode::Script, Status::LimitReached, Reason::LayoutLimit);
}

#[test]
fn grid_regions_follow_cell_order_and_a_broken_divider_blocks_the_page() {
    let mut page = Page::new(131, 87);
    let horizontal = [[11, 13], [42, 44], [73, 75]];
    let vertical = [[13, 15], [62, 64], [112, 114]];
    for [a, b] in horizontal {
        page.fill([13, a, 101, b - a], 190);
    }
    for [a, b] in vertical {
        page.fill([a, 11, b - a, 64], 190);
    }
    let lines = [
        [22, 30, 15, 3],
        [76, 20, 17, 3],
        [28, 58, 12, 3],
        [82, 52, 13, 3],
    ];
    for line in lines {
        page.fill(line, 34);
    }
    let draft = page.prepare(Mode::Print);
    page.assert_regions(&draft, &lines, &[RegionKind::Print; 4]);
    let grid = draft.layout.grid.as_ref().unwrap();
    assert_eq!(grid.horizontal, horizontal);
    assert_eq!(grid.vertical, vertical);
    assert!(draft.layout.gutter.is_none());
    page.assert_cover(&draft);

    page.fill([62, 21, 2, 4], 255);
    page.assert_abstains(Mode::Script, Status::UnresolvedGrid, Reason::UnresolvedGrid);
}
