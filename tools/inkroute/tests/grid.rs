use inkroute::layout::{Line, PrintPage, Rect, Status};
use inkroute::Crop;

const HORIZONTAL: [[u32; 2]; 4] = [[24, 26], [52, 56], [79, 82], [107, 109]];
const VERTICAL: [[u32; 2]; 4] = [[17, 20], [50, 52], [88, 92], [124, 127]];
const RULE: u8 = 207;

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

    fn rules(&mut self, horizontal: &[[u32; 2]], vertical: &[[u32; 2]], shade: u8) {
        let x = vertical[0][0];
        let y = horizontal[0][0];
        let w = vertical.last().unwrap()[1] - x;
        let h = horizontal.last().unwrap()[1] - y;
        for &[top, bottom] in horizontal {
            self.fill([x, top, w, bottom - top], shade);
        }
        for &[left, right] in vertical {
            self.fill([left, y, right - left, h], shade);
        }
    }

    fn faint(&mut self, x: u32, y: u32) -> Rect {
        for dx in [0, 5, 10] {
            self.fill([x + dx, y, 2, 3], 179);
        }
        [x, y, 12, 3]
    }

    fn scan(&self) -> PrintPage {
        let [w, h] = self.size;
        Crop::new(w, h, &self.pixels)
            .unwrap()
            .segment_print_page()
            .unwrap()
    }

    fn assert_abstains(&self, status: Status) {
        let result = self.scan();
        let [w, h] = self.size;
        assert_eq!(result.review.status, status);
        assert!(result.grid.is_none());
        assert!(result.review.cells.is_empty());
        assert!(result.review.lines().is_empty());
        assert!(result.faint.is_empty());
        assert_eq!(
            result.review.uncovered().collect::<Vec<_>>(),
            [[0, 0, w, h]]
        );
    }

    fn assert_uncovered(&self, result: &PrintPage, lines: &[Line]) {
        let [w, h] = self.size;
        let gaps: Vec<_> = result.review.uncovered().collect();
        for &[x, y, width, height] in &gaps {
            assert!(width > 0 && height > 0 && x + width <= w && y + height <= h);
        }
        // Check the exact complement without prescribing its rectangle tiling.
        for y in 0..h {
            for x in 0..w {
                let contains = |[a, b, width, height]: Rect| {
                    (a..a + width).contains(&x) && (b..b + height).contains(&y)
                };
                let covered = lines.iter().any(|line| contains(line.bounds));
                assert_eq!(
                    gaps.iter().filter(|&&gap| contains(gap)).count(),
                    usize::from(!covered),
                    "pixel ({x}, {y})"
                );
            }
        }
    }
}

#[test]
fn thick_gray_grid_orders_whole_page_proposals_and_keeps_empty_cells() {
    let mut page = Page::new(153, 137);
    page.rules(&HORIZONTAL, &VERTICAL, RULE);
    let [above, first, middle, last, below] = [
        [30, 5, 26, 3],
        [24, 33, 19, 3],
        [57, 68, 20, 4],
        [100, 98, 16, 3],
        [69, 128, 27, 3],
    ];
    for bounds in [above, first, middle, last, below] {
        page.fill(bounds, 40);
    }
    let first_faint = page.faint(26, 43);
    // The cell to the right has faint ink aligned with its neighbor's primary ink.
    let right_faint = page.faint(61, 33);
    let middle_faint = page.faint(96, 60);
    let lines = [
        (above, None),
        (first, Some(0)),
        (first_faint, Some(0)),
        (right_faint, Some(1)),
        (middle, Some(4)),
        (middle_faint, Some(5)),
        (last, Some(8)),
        (below, None),
    ]
    .map(|(bounds, cell)| Line { bounds, cell });

    let result = page.scan();
    assert_eq!(result.review.status, Status::Scanned);
    let grid = result.grid.as_ref().expect("complete grid");
    assert_eq!(grid.horizontal, HORIZONTAL);
    assert_eq!(grid.vertical, VERTICAL);
    assert_eq!(
        result.review.cells,
        [
            [20, 26, 30, 26],
            [52, 26, 36, 26],
            [92, 26, 32, 26],
            [20, 56, 30, 23],
            [52, 56, 36, 23],
            [92, 56, 32, 23],
            [20, 82, 30, 25],
            [52, 82, 36, 25],
            [92, 82, 32, 25],
        ]
    );
    assert_eq!(result.review.lines(), lines);
    assert_eq!(result.faint, [first_faint, right_faint, middle_faint]);
    page.assert_uncovered(&result, &lines);
}

#[test]
fn single_and_double_underlines_are_not_grids() {
    for rule_count in 1..=2 {
        let mut page = Page::new(147, 47);
        for y in [9, 27].into_iter().take(rule_count) {
            page.fill([26, y, 48, 3], 40);
            page.fill([19, y + 6, 105, 2], 65);
        }
        let result = page.scan();
        assert_eq!(result.review.status, Status::Scanned);
        assert!(result.grid.is_none());
        assert!(result.review.cells.is_empty());
        assert!(result.review.lines().iter().all(|line| line.cell.is_none()));
    }
}

#[test]
fn grid_requires_sufficient_width_and_ink_below_208() {
    let horizontal = [[12, 14], [38, 41], [64, 66]];
    let vertical = [[23, 25], [62, 65], [105, 107]];
    for (width, shade, accepted) in [(159, RULE, true), (189, RULE, false), (159, 208, false)] {
        let mut page = Page::new(width, 81);
        page.rules(&horizontal, &vertical, shade);
        let result = page.scan();
        assert_eq!(
            result.grid.is_some(),
            accepted,
            "width {width}, shade {shade}"
        );
        if accepted {
            assert_eq!(result.review.status, Status::Scanned);
            assert_eq!(result.review.cells.len(), 4);
        }
    }
}

#[test]
fn broken_inner_rule_rejects_the_entire_grid() {
    let mut page = Page::new(153, 137);
    page.rules(&HORIZONTAL, &VERTICAL, RULE);
    page.fill([50, 63, 2, 6], 255);
    page.fill([30, 5, 26, 3], 40);
    page.fill([24, 33, 19, 3], 40);
    page.faint(61, 89);
    page.assert_abstains(Status::UnresolvedGrid);
}

#[test]
fn missing_divider_segment_or_side_note_rejects_without_a_prefix() {
    for (rect, shade) in [
        ([50, 26, 2, 26], 255),
        ([42, 52, 6, 4], 255),
        ([3, 35, 8, 3], 60),
    ] {
        let mut page = Page::new(153, 137);
        page.rules(&HORIZONTAL, &VERTICAL, RULE);
        page.fill(rect, shade);
        page.assert_abstains(Status::UnresolvedGrid);
    }
}

#[test]
fn split_only_aligned_headings_and_join_only_a_small_contained_descender() {
    let mut page = Page::new(153, 137);
    page.rules(&HORIZONTAL, &VERTICAL, RULE);
    let title = [22, 1, 74, 5];
    let headers = [[23, 10, 9, 4], [57, 10, 12, 4], [96, 10, 10, 4]];
    for bounds in [
        title,
        headers[0],
        headers[1],
        headers[2],
        [22, 28, 20, 12],
        [29, 41, 4, 2],
        [56, 28, 20, 12],
        [74, 41, 4, 2],
    ] {
        page.fill(bounds, 35);
    }
    let result = page.scan();
    let lines = result.review.lines();
    assert_eq!(
        lines.iter().map(|line| line.bounds).collect::<Vec<_>>(),
        [
            title,
            headers[0],
            headers[1],
            headers[2],
            [22, 28, 20, 15],
            [56, 28, 20, 12],
            [74, 41, 4, 2]
        ]
    );
    assert!(lines[..4].iter().all(|line| line.cell.is_none()));
    page.fill([32, 10, 25, 4], 35);
    assert_eq!(page.scan().review.lines()[1].bounds, [23, 10, 83, 4]);
}

#[test]
fn repeated_underlines_below_the_line_limit_are_not_a_table() {
    let mut page = Page::new(60, 800);
    for y in (1..775).step_by(3) {
        page.fill([7, y, 45, 1], 50);
    }
    let result = page.scan();
    assert_eq!(result.review.status, Status::Scanned);
    assert_eq!(result.review.lines().len(), 258);
    assert!(result.grid.is_none());
}

#[test]
fn more_than_sixteen_columns_rejects_without_a_prefix() {
    let mut page = Page::new(661, 137);
    let vertical: Vec<_> = (0..=17).map(|i| [19 + 34 * i, 22 + 34 * i]).collect();
    page.rules(&HORIZONTAL, &vertical, RULE);
    page.fill([30, 5, 26, 3], 40);
    page.fill([27, 33, 18, 3], 40);
    page.faint(30, 65);
    page.assert_abstains(Status::LimitReached);
}
