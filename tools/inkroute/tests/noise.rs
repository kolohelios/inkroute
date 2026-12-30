use inkroute::layout::{Layout, Line, Rect, Status};
use inkroute::Crop;

struct Page(u32, u32, Vec<u8>);

impl Page {
    fn new(w: u32, h: u32) -> Self {
        Self(w, h, vec![255; (w * h) as usize])
    }

    fn paint(&mut self, [x, y, w, h]: Rect, shade: u8) {
        for row in y..y + h {
            let start = (row * self.0 + x) as usize;
            self.2[start..start + w as usize].fill(shade);
        }
    }

    fn faint_line(&mut self, x: u32, y: u32) -> Rect {
        for dx in [0, 5, 10] {
            self.paint([x + dx, y, 2, 3], 207);
        }
        [x, y, 12, 3]
    }

    fn crop(&self) -> Crop<'_> {
        Crop::new(self.0, self.1, &self.2).unwrap()
    }

    fn assert_print(&self, gutter: Option<[u32; 2]>, bounds: &[Rect], faint: &[Rect]) {
        let page = self.crop().segment_print_page().unwrap();
        let lines: Vec<_> = bounds
            .iter()
            .map(|&bounds| Line { bounds, cell: None })
            .collect();
        assert_eq!(page.gutter, gutter);
        assert_eq!(page.review.status, Status::Scanned);
        assert_eq!(page.review.lines(), lines);
        assert_eq!(page.faint, faint);
    }
}

#[test]
fn many_separated_specks_do_not_change_a_strong_line_or_legacy_paths() {
    let mut page = Page::new(35, 172);
    let strong = [10, 165, 15, 2];
    page.paint(strong, 40);
    page.assert_print(None, &[strong], &[]);
    for n in 0..40 {
        page.paint([2, 4 * n, 1, 1], 40);
    }
    page.paint([2, 165, 1, 1], 40);
    page.assert_print(None, &[strong], &[]);

    let crop = page.crop();
    let (legacy, faint) = crop.segment_print().unwrap();
    let full = [0, 0, 10_000, 10_000];
    let mixed = crop.segment([35, 172], full, Layout::Mixed, &[]).unwrap();
    assert!(faint.is_empty());
    assert_eq!(legacy, mixed);
    assert_eq!(legacy.lines().len(), 41);
    assert_eq!(legacy.lines()[40].bounds, [2, 165, 23, 2]);
}

#[test]
fn corners_and_margins_do_not_wrap_across_rows() {
    let mut page = Page::new(35, 12);
    // The first two pixels are consecutive in memory, not neighbors on paper.
    for (x, y) in [(34, 0), (0, 1), (34, 6), (0, 11), (34, 11)] {
        page.paint([x, y, 1, 1], 40);
    }
    page.paint([33, 0, 1, 1], 208); // At the paper threshold: no support.
    page.assert_print(None, &[], &[]);
}

#[test]
fn isolated_dark_pixel_on_a_faint_row_does_not_block_recovery() {
    let mut page = Page::new(35, 16);
    let strong = [8, 2, 12, 2];
    page.paint(strong, 40);
    let faint = page.faint_line(8, 9);
    page.paint([22, 10, 1, 1], 40); // Three columns from the nearest faint pixel.
    assert!(page.crop().segment_print().unwrap().1.is_empty());
    page.assert_print(None, &[strong, faint], &[faint]);
}

#[test]
fn blocker_immediately_beside_faint_rows_but_not_a_bridge() {
    for (y, support) in [(0, 2), (4, 2)] {
        let mut page = Page::new(35, 5);
        let faint = page.faint_line(8, 1);
        page.paint([24, support, 1, 1], 160);
        page.paint([26, y, 1, 1], 40);
        page.assert_print(None, &[faint], &[faint]);
    }
    // The two short fragments only meet the support threshold together.
    let mut page = Page::new(35, 5);
    for x in [8, 13, 18] {
        page.paint([x, 0, 2, 2], 160);
        page.paint([x, 3, 2, 2], 160);
    }
    let dot = [26, 2, 1, 1];
    page.paint([24, 0, 1, 1], 160);
    page.paint(dot, 40);
    page.assert_print(None, &[dot], &[]);
}

#[test]
fn radius_two_singleton_three_columns_outside_either_edge_allows_recovery() {
    for (dot, support, paper) in [(5, 7, 6), (22, 20, 21)] {
        let mut page = Page::new(35, 16);
        let strong = [8, 2, 12, 2];
        page.paint(strong, 40);
        let faint = page.faint_line(8, 9);
        // The one-row bridge supports the dot diagonally at radius two,
        // without changing the supported faint span (columns 8 through 19).
        page.paint([support, 9, 1, 1], 128);
        page.paint([paper, 10, 1, 1], 208);
        page.paint([dot, 10, 1, 1], 127);
        page.paint([31, 10, 1, 1], 40); // Removed by the first filter, before counting dark pixels.
        page.assert_print(None, &[strong, faint], &[faint]);

        let (legacy, legacy_faint) = page.crop().segment_print().unwrap();
        assert_eq!(legacy.status, Status::Scanned);
        let bounds: Vec<_> = legacy.lines().iter().map(|line| line.bounds).collect();
        assert_eq!(bounds, [strong, [dot, 10, 32 - dot, 1]]);
        assert!(legacy_faint.is_empty());
    }
}

#[test]
fn close_inside_and_diagonally_adjacent_singletons_stay_primary() {
    for (dot, neighbor) in [
        (6, None),  // Two columns outside the left edge.
        (21, None), // Two columns outside the right edge.
        (11, None), // Inside the span, two columns from either stroke.
        // Far enough outside, but with a Chebyshev-1 neighbor.
        (5, Some(6)),
        (22, Some(21)),
    ] {
        let mut page = Page::new(35, 16);
        page.faint_line(8, 9);
        if let Some(x) = neighbor {
            page.paint([x, 9, 1, 1], 207);
        }
        let dot = [dot, 10, 1, 1];
        page.paint(dot, 127);
        page.assert_print(None, &[dot], &[]);
    }
}

#[test]
fn far_singleton_stays_primary_when_faint_evidence_does_not_qualify() {
    let mut page = Page::new(35, 16);
    page.faint_line(8, 9);
    page.paint([13, 9, 2, 3], 255); // Only two strokes, not three.
    page.paint([20, 9, 1, 1], 207);
    let dot = [22, 10, 1, 1];
    page.paint(dot, 127);
    page.assert_print(None, &[dot], &[]);
}

#[test]
fn two_dark_pixels_in_one_faint_band_stay_primary() {
    let mut page = Page::new(35, 16);
    page.faint_line(8, 9);
    page.paint([20, 10, 1, 1], 207);
    // Two primary bands, but just one contiguous band at the faint threshold.
    let dots = [[22, 9, 1, 1], [22, 11, 1, 1]];
    for dot in dots {
        page.paint(dot, 127);
    }
    page.assert_print(None, &dots, &[]);
}

#[test]
fn nearby_dot_and_radius_two_diagonal_survive() {
    let mut page = Page::new(35, 13);
    page.paint([10, 5, 9, 2], 40);
    page.paint([6, 5, 1, 1], 127);
    page.paint([8, 5, 1, 1], 207); // The dot's only neighbor below 208.
    page.paint([23, 5, 1, 1], 40);
    page.paint([25, 7, 1, 1], 40); // Chebyshev distance two from (23, 5).
    page.assert_print(None, &[[6, 5, 20, 3]], &[]);
}

#[test]
fn supported_bands_still_have_a_512_proposal_cap() {
    let mut page = Page::new(35, 2570);
    let bands: Vec<_> = (0..513).map(|n| [9, 4 + n * 5, 12, 2]).collect();
    for &band in &bands[..512] {
        page.paint(band, 40);
    }
    page.paint([2, 0, 1, 1], 40);
    page.assert_print(None, &bands[..512], &[]);
    page.paint(bands[512], 40);
    let overflow = page.crop().segment_print_page().unwrap();
    assert_eq!(overflow.review.status, Status::LimitReached);
    assert!(overflow.review.lines().is_empty() && overflow.faint.is_empty());
    assert_eq!(
        overflow.review.uncovered().collect::<Vec<_>>(),
        [[0, 0, 35, 2570]]
    );
}

#[test]
fn recovered_faint_band_counts_toward_the_512_proposal_cap() {
    let mut page = Page::new(35, 2570);
    let mut bands: Vec<_> = (0..511).map(|n| [9, 4 + n * 5, 12, 2]).collect();
    for &band in &bands {
        page.paint(band, 40);
    }
    page.paint([2, 0, 1, 1], 40);
    let faint = page.faint_line(9, 2559);
    page.paint([21, 2559, 1, 1], 207);
    page.paint([23, 2560, 1, 1], 127);
    bands.push(faint);
    page.assert_print(None, &bands, &[faint]);
    page.paint([9, 2564, 12, 2], 40);
    let overflow = page.crop().segment_print_page().unwrap();
    assert_eq!(overflow.review.status, Status::LimitReached);
    assert!(overflow.review.lines().is_empty() && overflow.faint.is_empty());
    assert_eq!(
        overflow.review.uncovered().collect::<Vec<_>>(),
        [[0, 0, 35, 2570]]
    );
}

#[test]
fn both_columns_filter_specks_after_the_gutter_is_chosen() {
    let mut page = Page::new(113, 21);
    let bands = [
        [5, 4, 35, 2],
        [5, 14, 35, 2],
        [73, 4, 34, 2],
        [73, 14, 34, 2],
    ];
    for band in bands {
        page.paint(band, 40);
    }
    // These specks set the raw gutter edges but must not become proposals.
    page.paint([43, 9, 1, 1], 40);
    page.paint([69, 9, 1, 1], 40);
    page.assert_print(Some([44, 69]), &bands, &[]);

    // Give the same specks radius-two support. Both are on row 9, so the
    // singleton check must run per column, without moving the raw gutter.
    let left = page.faint_line(29, 8);
    let right = page.faint_line(72, 8);
    page.paint([41, 8, 1, 1], 207);
    page.paint([71, 8, 1, 1], 207);
    page.assert_print(
        Some([44, 69]),
        &[bands[0], left, bands[1], bands[2], right, bands[3]],
        &[left, right],
    );
}
