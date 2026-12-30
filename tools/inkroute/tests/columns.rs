use inkroute::layout::{Line, Rect, Review, Status};
use inkroute::Crop;

struct Page {
    w: u32,
    h: u32,
    pixels: Vec<u8>,
}

impl Page {
    fn new(w: u32, h: u32) -> Self {
        Self {
            w,
            h,
            pixels: vec![255; (w * h) as usize],
        }
    }

    fn paint(&mut self, [x, y, w, h]: Rect, shade: u8) {
        for row in y..y + h {
            let start = (row * self.w + x) as usize;
            self.pixels[start..start + w as usize].fill(shade);
        }
    }

    fn dark(&mut self, boxes: &[Rect]) {
        for &bounds in boxes {
            self.paint(bounds, 40);
        }
    }

    fn faint(&mut self, x: u32, y: u32) -> Rect {
        for dx in [0, 5, 10] {
            self.paint([x + dx, y, 2, 3], 207);
        }
        [x, y, 12, 3]
    }

    fn crop(&self) -> Crop<'_> {
        Crop::new(self.w, self.h, &self.pixels).unwrap()
    }

    fn assert_uncovered(&self, review: &Review, covered: &[Rect]) {
        let gaps: Vec<_> = review.uncovered().collect();
        for &[x, y, w, h] in &gaps {
            assert!(w > 0 && h > 0 && x + w <= self.w && y + h <= self.h);
        }
        for y in 0..self.h {
            for x in 0..self.w {
                let inside = |&[a, b, w, h]: &Rect| x >= a && x < a + w && y >= b && y < b + h;
                assert_eq!(
                    gaps.iter().filter(|r| inside(r)).count(),
                    usize::from(!covered.iter().any(inside)),
                    "pixel ({x}, {y})"
                );
            }
        }
    }

    fn assert_empty_review(&self, review: &Review, status: Status) {
        assert_eq!(review.status, status);
        assert!(review.lines().is_empty());
        assert!(review.cells.is_empty());
        assert!(review.manual().is_empty());
        assert_eq!(review.suppressed, 0);
        assert_eq!(
            review.uncovered().collect::<Vec<_>>(),
            [[0, 0, self.w, self.h]]
        );
    }
}

fn assert_lines(review: &Review, boxes: &[Rect]) {
    let expected: Vec<_> = boxes
        .iter()
        .map(|&bounds| Line { bounds, cell: None })
        .collect();
    assert_eq!(review.lines(), expected);
}

#[test]
fn odd_page_orders_aligned_and_staggered_lines_by_column() {
    for offset in [0, 4] {
        let mut page = Page::new(113, 23);
        let [l1, l2, r1, r2] = [
            [5, 4, 39, 3],
            [9, 14, 30, 2],
            [68, 4 + offset, 34, 3],
            [72, 14 + offset, 41, 4],
        ];
        let boxes = [l1, l2, r1, r2];
        page.dark(&boxes);
        let crop = page.crop();
        let result = crop.segment_print_page().unwrap();
        assert_eq!(result.review.status, Status::Scanned);
        assert_eq!(result.gutter, Some([44, 68]));
        assert!(result.faint.is_empty());
        assert_lines(&result.review, &boxes);
        page.assert_uncovered(&result.review, &boxes);

        let (legacy, faint) = crop.segment_print().unwrap();
        assert!(faint.is_empty());
        if offset == 0 {
            assert_lines(&legacy, &[[5, 4, 97, 3], [9, 14, 104, 4]]);
        } else {
            assert_lines(&legacy, &[l1, r1, l2, r2]);
        }
    }
}

#[test]
fn gutter_and_side_spans_use_ceil_thresholds_and_faint_ink() {
    // At width 289 the minimum gap is 25 and each side must span 49 pixels.
    for (l_width, r_start, r_width, shade, expected) in [
        (49, 81, 49, 208, Some([56, 81])),
        (49, 80, 49, 208, None),
        (48, 81, 49, 208, None),
        (49, 81, 48, 208, None),
        (49, 81, 49, 207, None),
    ] {
        let mut page = Page::new(289, 19);
        for y in [3, 12] {
            page.dark(&[[56 - l_width, y, l_width, 2], [r_start, y, r_width, 2]]);
        }
        // Only 207 extends the left ink span into the gap, reducing it to 24.
        page.paint([56, 3, 1, 1], shade);
        let crop = page.crop();
        let result = crop.segment_print_page().unwrap();
        assert_eq!(result.gutter, expected);
        assert_eq!(result.review.status, Status::Scanned);
        if expected.is_none() {
            assert_eq!((result.review, result.faint), crop.segment_print().unwrap());
        }
    }
}

#[test]
fn recovers_right_faint_line_in_page_pixels_even_alongside_left_dark_ink() {
    let mut page = Page::new(115, 29);
    let [l1, l2, r1, r2] = [
        [5, 4, 38, 2],
        [8, 10, 31, 5],
        [69, 4, 36, 2],
        [73, 20, 35, 3],
    ];
    page.dark(&[l1, l2, r1, r2]);
    let faint = page.faint(75, 11);
    let crop = page.crop();
    assert!(crop.segment_print().unwrap().1.is_empty());

    let result = crop.segment_print_page().unwrap();
    assert_eq!(result.review.status, Status::Scanned);
    assert_eq!(result.gutter, Some([43, 69]));
    assert_eq!(result.faint, [faint]);
    let boxes = [l1, l2, r1, faint, r2];
    assert_lines(&result.review, &boxes);
    page.assert_uncovered(&result.review, &boxes);
}

#[test]
fn single_column_with_indents_and_word_spaces_matches_legacy() {
    let mut page = Page::new(117, 37);
    page.dark(&[
        [6, 4, 25, 2],
        [57, 4, 34, 2],
        [29, 12, 52, 3],
        [12, 20, 31, 2],
        [69, 20, 27, 2],
    ]);
    let faint = page.faint(39, 28);
    let crop = page.crop();
    let legacy = crop.segment_print().unwrap();
    assert_eq!(legacy.1, [faint]);
    let result = crop.segment_print_page().unwrap();
    assert_eq!(result.gutter, None);
    assert_eq!((result.review, result.faint), legacy);
}

#[test]
fn spanning_title_interrupts_the_gutter_and_preserves_one_column_behavior() {
    let mut page = Page::new(113, 29);
    page.dark(&[
        [18, 2, 80, 3],
        [5, 10, 39, 3],
        [68, 10, 34, 3],
        [5, 20, 39, 3],
        [68, 20, 34, 3],
    ]);
    let crop = page.crop();
    let result = crop.segment_print_page().unwrap();
    // Known limitation: without a full-height gap, aligned lines still merge.
    assert_eq!(result.gutter, None);
    assert_eq!((result.review, result.faint), crop.segment_print().unwrap());
}

#[test]
fn ambiguous_gutters_or_unsupported_columns_leave_the_page_uncovered() {
    for (left_rows, right_rows, third) in [
        (&[3, 12][..], &[3, 12][..], true),
        (&[3, 12][..], &[3][..], false),
        (&[3][..], &[3, 12][..], false),
        (&[3, 12][..], &[14, 23][..], false), // Blocks touch but do not overlap.
    ] {
        let mut page = Page::new(151, 29);
        let third_rows = if third { left_rows } else { &[] };
        for (x, rows) in [(4, left_rows), (56, right_rows), (108, third_rows)] {
            for &y in rows {
                page.dark(&[[x, y, 27, 2]]);
            }
        }
        // A recoverable faint line cannot stand in for a second primary line.
        page.faint(60, 8);
        let result = page.crop().segment_print_page().unwrap();
        assert_eq!(result.gutter, None);
        assert!(result.faint.is_empty());
        page.assert_empty_review(&result.review, Status::UnresolvedColumns);
    }
}

#[test]
fn combined_primary_and_faint_limit_discards_every_proposal() {
    let mut page = Page::new(113, 1043);
    for n in 0..255 {
        let y = 12 + n * 4;
        page.dark(&[[5, y, 39, 2], [68, y, 37, 2]]);
    }
    page.dark(&[[5, 1032, 39, 2]]);
    let faint = page.faint(77, 3);
    let at_limit = page.crop().segment_print_page().unwrap();
    assert_eq!(at_limit.review.status, Status::Scanned);
    assert_eq!(at_limit.gutter, Some([44, 68]));
    assert_eq!(at_limit.review.lines().len(), 512);
    assert_eq!(at_limit.faint, [faint]);

    page.faint(77, 1036);
    let overflow = page.crop().segment_print_page().unwrap();
    assert!(overflow.faint.is_empty());
    page.assert_empty_review(&overflow.review, Status::LimitReached);
}
