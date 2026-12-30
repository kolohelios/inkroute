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
    let faint = [8, 9, 12, 3];
    page.paint(strong, 40);
    for x in [8, 13, 18] {
        page.paint([x, 9, 2, 3], 207);
    }
    page.paint([22, 10, 1, 1], 40); // Three columns from the nearest faint pixel.
    assert!(page.crop().segment_print().unwrap().1.is_empty());
    page.assert_print(None, &[strong, faint], &[faint]);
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
}
