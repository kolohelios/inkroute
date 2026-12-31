//! Offline visual proposals only. No OCR workers, reference input or page template.
mod blocks;
#[cfg(feature = "draft-cli")]
mod outlines;

#[cfg(feature = "draft-cli")]
pub(crate) fn with_outlines(page: &Page, rgb: &[u8]) -> Report {
    let mut report = detect(page, rgb);
    outlines::extend(&mut report, page, rgb);
    report
}
pub mod diagram;
pub mod forms;
pub mod mixed;
mod rules;

use crate::{png::Page, script::Kind, Crop, MAX_PIXELS};
use serde::Serialize;

/// Source pixel bounds as [left, top, width, height].
pub type Box4 = [usize; 4];
const MAX: usize = 128;

fn pixel_count(width: usize, height: usize) -> Option<usize> {
    width
        .checked_mul(height)
        .filter(|n| (1..=MAX_PIXELS).contains(n))
}

#[derive(Serialize, Debug)]
pub struct Region {
    pub kind: &'static str,
    pub bounds: Box4,
    pub style: &'static str,
}

/// Review-only region proposals for a single source page.
///
/// For downstream analysis, dimensions must be nonzero with at most 4,194,304
/// pixels. The report may contain at most 128 regions, each with positive width
/// and height and bounds wholly inside the page.
#[derive(Serialize, Debug)]
pub struct Report {
    pub version: u8,
    pub width: usize,
    pub height: usize,
    pub review_required: bool,
    pub truncated: bool,
    pub regions: Vec<Region>,
}
impl Report {
    // Reports are publicly constructible; validate bounds before analyzing them.
    fn valid_for(&self, gray: &[u8]) -> bool {
        pixel_count(self.width, self.height) == Some(gray.len())
            && self.regions.len() <= MAX
            && self.regions.iter().all(|r| {
                let [x, y, w, h] = r.bounds;
                w > 0
                    && h > 0
                    && x.checked_add(w).is_some_and(|end| end <= self.width)
                    && y.checked_add(h).is_some_and(|end| end <= self.height)
            })
    }

    fn push(&mut self, kind: &'static str, bounds: Box4) {
        self.push_styled(kind, bounds, "unknown");
    }

    fn push_styled(&mut self, kind: &'static str, bounds: Box4, style: &'static str) {
        if self.regions.len() >= MAX {
            self.truncated = true;
            return;
        }
        self.regions.push(Region {
            kind,
            bounds,
            style,
        });
    }
}
/// Propose visual regions without executing recognition workers.
///
/// Supply tightly packed, row-major grayscale and RGB for the same page, with
/// one and three bytes per pixel respectively. Dimensions must be nonzero and
/// the page may contain at most 4,194,304 pixels. Invalid input yields no regions.
pub fn detect(page: &Page, rgb: &[u8]) -> Report {
    let (w, h) = (page.width as usize, page.height as usize);
    let mut report = Report {
        version: 1,
        width: w,
        height: h,
        review_required: true,
        truncated: false,
        regions: vec![],
    };
    if pixel_count(w, h) != Some(page.pixels.len()) || rgb.len() != 3 * page.pixels.len() {
        return report;
    }
    blocks::find(&mut report, rgb, &page.pixels);
    rules::find(&mut report, &page.pixels);
    // Only the residual analysis mask excludes large visual blocks. The input,
    // including ink that crosses boundaries, stays available for inspection.
    let mut residual = page.pixels.clone();
    for region in &report.regions {
        let [x, y, width, height] = region.bounds;
        for r in y..y + height {
            residual[r * w + x..r * w + x + width].fill(255);
        }
    }
    let mut y = 0;
    let active = |row: usize| {
        residual[row * w..(row + 1) * w]
            .iter()
            .filter(|&&v| v < 144)
            .take(4)
            .count()
            == 4
    };
    while y < h {
        if !active(y) {
            y += 1;
            continue;
        }
        let top = y;
        while y < h && active(y) {
            y += 1;
        }
        if y - top < 6 {
            continue;
        }
        // Split wide gutters before estimating slant. Avoid interpreting a
        // thin connector or scan edge alone as a line of writing.
        let mut start = None;
        let (mut right, mut ink) = (0, 0);
        let height = y - top;
        for x in 0..=w {
            if x < w {
                let n = (top..y).filter(|r| residual[r * w + x] < 144).count();
                if n > 0 {
                    start.get_or_insert(x);
                    right = x + 1;
                    ink += n;
                    continue;
                }
                if x < right + height.max(24) {
                    continue;
                }
            }
            let Some(left) = start.take() else {
                continue;
            };
            let width = right - left;
            let mass = std::mem::take(&mut ink);
            if width < 12 || width < height || mass * 20 < width * height {
                continue;
            }
            report.push("text", [left, top, width, height]);
            if report.truncated {
                return report;
            }
            if height > h / 8 {
                continue;
            }
            let pixels: Vec<_> = (top..y)
                .flat_map(|r| &page.pixels[r * w + left..r * w + right])
                .copied()
                .collect();
            if let (Some(region), Ok(crop)) = (
                report.regions.last_mut(),
                Crop::new(width as u32, height as u32, &pixels),
            ) {
                region.style = match crop.classify_script().kind {
                    Kind::Print => "print",
                    Kind::CursiveLine => "cursive",
                    Kind::Unknown => "unknown",
                };
            }
        }
    }
    report
}
#[cfg(test)]
mod tests {
    use super::*;

    fn report(width: u32, height: u32, paint: impl Fn(usize, usize) -> [u8; 3]) -> Report {
        let mut rgb = Vec::new();
        let mut pixels = Vec::new();
        for y in 0..height as usize {
            for x in 0..width as usize {
                let color = paint(x, y);
                rgb.extend_from_slice(&color);
                pixels.push(color[1]);
            }
        }
        detect(
            &Page {
                width,
                height,
                pixels,
            },
            &rgb,
        )
    }

    #[test]
    fn invalid_public_inputs_yield_no_proposals() {
        let page = Page {
            width: 4,
            height: 4,
            pixels: vec![255; 16],
        };
        assert!(detect(&page, &[]).regions.is_empty());
        assert!(mixed::bands(&[], 4, 4).is_empty());
        assert!(mixed::bands(&[], usize::MAX, 2).is_empty());

        let rgb = [255; 48];
        let mut report = detect(&page, &rgb);
        report.push("shape", [usize::MAX, 0, 2, 4]);
        report.push("ruled", [0, 0, 4, 5]);
        assert!(diagram::propose(&report, &page.pixels).nodes.is_empty());
        assert!(forms::propose(&report, &page.pixels, &rgb)
            .fields
            .is_empty());
        assert!(mixed::plan(&report, &page.pixels, &rgb).bands.is_empty());
    }

    #[test]
    fn paper_and_tiny_inputs_are_not_nodes() {
        for (w, h) in [(1, 1), (1, 100), (32, 2), (100, 100), (240, 360)] {
            assert!(report(w, h, |_, _| [245, 230, 184]).regions.is_empty());
        }
    }

    #[test]
    fn connected_fills_and_separate_ruling() {
        let result = report(400, 320, |x, y| {
            if (40..112).contains(&y) && ((20..120).contains(&x) || (200..300).contains(&x))
                || (74..77).contains(&y) && (120..200).contains(&x)
            {
                [180, 214, 225]
            } else if (40..360).contains(&x) && [160, 192, 224, 256].contains(&y) {
                [130; 3]
            } else {
                [255; 3]
            }
        });
        let kinds: Vec<_> = result.regions.iter().map(|r| r.kind).collect();
        assert_eq!(kinds, ["shape", "shape", "ruled"]);
        assert!(!result.truncated);
    }

    #[test]
    fn overflow_is_visible() {
        let result = report(100, 1800, |x, y| {
            if y % 12 < 7 && (10..80).contains(&x) {
                [30; 3]
            } else {
                [255; 3]
            }
        });
        assert_eq!(result.regions.len(), MAX);
        assert!(result.truncated && result.review_required);
    }
}
