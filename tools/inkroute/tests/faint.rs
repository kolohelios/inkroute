use inkroute::layout::{Layout, Line, Rect, Review, Status};
use inkroute::Crop;

const FULL: [u16; 4] = [0, 0, 10_000, 10_000];
const PAPER: u8 = 247;
const FAINT: u8 = 174;
const DARK: u8 = 40;
const GLYPHS: [&str; 9] = [
    ".####.   #####.   .####.   ######   ##..##   .####.",
    "##..##   ##..##   ##..##   ..##..   ##..##   ##..##",
    "##..##   ##..##   ##....   ..##..   ##..##   ##..##",
    "##..##   ##..##   ##....   ..##..   ##..##   ##..##",
    "######   #####.   ##....   ..##..   ######   ##..##",
    "##..##   ####..   ##....   ..##..   ##..##   ##..##",
    "##..##   ##.##.   ##....   ..##..   ##..##   ##..##",
    "##..##   ##..##   ##..##   ..##..   ##..##   ##..##",
    "##..##   ##..##   .####.   ..##..   ##..##   .####.",
];

struct Page {
    width: u32,
    height: u32,
    pixels: Vec<u8>,
}

impl Page {
    fn new(width: u32, height: u32) -> Self {
        Self {
            width,
            height,
            pixels: vec![PAPER; (width * height) as usize],
        }
    }

    fn fill(&mut self, [x, y, w, h]: Rect, shade: u8) {
        for row in y..y + h {
            let start = (row * self.width + x) as usize;
            self.pixels[start..start + w as usize].fill(shade);
        }
    }

    fn faint(&mut self, x: u32, y: u32) -> Rect {
        for (dy, row) in GLYPHS.iter().enumerate() {
            for (dx, pixel) in row.bytes().enumerate() {
                if pixel == b'#' {
                    self.fill([x + dx as u32, y + dy as u32, 1, 1], FAINT);
                }
            }
        }
        [x, y, GLYPHS[0].len() as u32, GLYPHS.len() as u32]
    }

    fn crop(&self) -> Crop<'_> {
        Crop::new(self.width, self.height, &self.pixels).unwrap()
    }

    fn mixed(&self) -> Review {
        self.crop()
            .segment([self.width, self.height], FULL, Layout::Mixed, &[])
            .unwrap()
    }
}

fn line(bounds: Rect) -> Line {
    Line { bounds, cell: None }
}

fn assert_encloses([x, y, w, h]: Rect, [a, b, c, d]: Rect) {
    assert!(x <= a && y <= b && x + w >= a + c && y + h >= b + d);
}

#[test]
fn recovers_faint_print_before_between_and_after_unchanged_dark_bands() {
    let mut page = Page::new(89, 71);
    let first = page.faint(9, 4);
    let middle = page.faint(24, 27);
    let last = page.faint(15, 55);
    let dark = [[43, 17, 29, 5], [3, 41, 32, 7]];
    for bounds in dark {
        page.fill(bounds, DARK);
    }

    let baseline = page.mixed();
    assert_eq!(baseline.status, Status::Scanned);
    assert_eq!(baseline.lines(), dark.map(line));

    let (review, recovered) = page.crop().segment_print().unwrap();
    assert_eq!(review.status, Status::Scanned);
    assert_eq!(recovered.len(), 3);
    for (bounds, ink) in recovered.iter().copied().zip([first, middle, last]) {
        assert_encloses(bounds, ink);
    }
    assert_eq!(
        review.lines(),
        [recovered[0], dark[0], recovered[1], dark[1], recovered[2]].map(line)
    );
    assert_eq!(page.mixed(), baseline);

    let gaps: Vec<_> = review.uncovered().collect();
    for y in 0..page.height {
        for x in 0..page.width {
            let contains = |[a, b, w, h]: Rect| (a..a + w).contains(&x) && (b..b + h).contains(&y);
            let covered = review.lines().iter().any(|l| contains(l.bounds));
            assert_eq!(
                gaps.iter().filter(|&&r| contains(r)).count(),
                usize::from(!covered),
                "pixel ({x}, {y})"
            );
        }
    }
}

#[test]
fn recovers_faint_only_print_in_an_odd_sized_crop() {
    let mut page = Page::new(79, 23);
    let ink = page.faint(22, 10);
    assert!(page.mixed().lines().is_empty());

    let (review, recovered) = page.crop().segment_print().unwrap();
    assert_eq!(review.status, Status::Scanned);
    assert_eq!(recovered.len(), 1);
    assert_encloses(recovered[0], ink);
    assert_eq!(review.lines(), [line(recovered[0])]);
}

#[test]
fn ignores_non_text_faint_marks() {
    for (label, marks) in [
        ("specks", vec![[8, 4, 1, 1], [31, 12, 1, 1], [57, 21, 1, 1]]),
        ("paired specks", vec![[8, 4, 1, 2], [31, 4, 1, 2]]),
        ("paired bars", vec![[8, 4, 2, 10], [31, 4, 2, 10]]),
        ("horizontal rules", vec![[0, 7, 73, 1], [6, 19, 60, 1]]),
        ("vertical rule", vec![[30, 3, 1, 23]]),
        ("solid patch", vec![[11, 7, 40, 13]]),
        ("uniform shading", vec![[0, 0, 73, 29]]),
    ] {
        let mut page = Page::new(73, 29);
        for bounds in marks {
            page.fill(bounds, FAINT);
        }
        let (review, recovered) = page.crop().segment_print().unwrap();
        assert!(recovered.is_empty(), "{label}: {recovered:?}");
        assert!(review.lines().is_empty(), "{label}: {:?}", review.lines());
        assert_eq!(review.uncovered().collect::<Vec<_>>(), [[0, 0, 73, 29]]);
    }
}

#[test]
fn does_not_recover_faint_marks_alongside_a_dark_band() {
    let mut page = Page::new(89, 31);
    page.faint(33, 11);
    // The faint text is outside the dark box horizontally, but all except
    // one row on either side shares the dark band's vertical span.
    let dark = [4, 12, 20, 7];
    page.fill(dark, DARK);

    let (review, recovered) = page.crop().segment_print().unwrap();
    assert!(recovered.is_empty());
    assert_eq!(review.lines(), [line(dark)]);
}

#[test]
fn aligned_specks_do_not_push_a_full_draft_over_the_attempt_limit() {
    let mut page = Page::new(89, 149);
    for n in 0..32 {
        page.fill([6, 16 + n * 4, 28, 2], DARK);
    }
    for x in [3, 16, 28, 36, 53] {
        page.fill([x, 5, 1, 2], FAINT);
    }
    let (review, recovered) = page.crop().segment_print().unwrap();
    assert!(recovered.is_empty());
    assert_eq!(review.lines().len(), 32);
    assert_eq!(review, page.mixed());
}

#[test]
fn combined_limit_discards_both_dark_and_recovered_boxes() {
    let mut page = Page::new(73, 2081);
    for n in 0..511 {
        page.fill([6, 20 + n * 4, 13, 2], DARK);
    }
    page.faint(11, 4);
    let (review, recovered) = page.crop().segment_print().unwrap();
    assert_eq!(review.status, Status::Scanned);
    assert_eq!(review.lines().len(), 512);
    assert_eq!(recovered.len(), 1);

    page.faint(18, 2068);
    assert_eq!(page.mixed().lines().len(), 511);
    let (review, recovered) = page.crop().segment_print().unwrap();
    assert_eq!(review.status, Status::LimitReached);
    assert!(review.lines().is_empty());
    assert!(recovered.is_empty());
    assert_eq!(review.uncovered().collect::<Vec<_>>(), [[0, 0, 73, 2081]]);
}
