//! Conservative, integer-only deskew for grayscale crops.

use std::borrow::Cow;

use serde::Serialize;

use crate::{layout::Rect, Crop, Failure, MAX_PIXELS};

mod estimate;

const MAX_DIMENSION: usize = 10_000;
const MAX_SLOPE: i32 = 120;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Reason {
    Corrected,
    NoSkew,
    InsufficientEvidence,
    SizeLimit,
}

#[derive(Debug)]
pub struct Deskewed<'a> {
    pub pixels: Cow<'a, [u8]>,
    pub height: u32,
    /// Vertical displacement per 1,000 columns, or zero if unchanged.
    pub slope: i32,
    pub reason: Reason,
}

fn q(slope: i32, x: usize) -> i32 {
    // Inputs are bounded by MAX_SLOPE and MAX_DIMENSION. Euclidean division
    // floors negative results, matching Python's // with a positive divisor.
    (slope * x as i32 + 500).div_euclid(1000)
}

fn within_limits(width: usize, height: usize) -> bool {
    (1..=MAX_DIMENSION).contains(&width)
        && (1..=MAX_DIMENSION).contains(&height)
        && width * height <= MAX_PIXELS
}

impl Crop<'_> {
    /// Deskew by shifting columns vertically and filling exposed pixels with
    /// white. The width is unchanged; uncorrected crops borrow the input.
    /// Input sides above the draft limit (10,000) return `InvalidCrop`;
    /// expansion beyond the draft limits leaves an admitted crop unchanged.
    pub fn deskew(&self) -> Result<Deskewed<'_>, Failure> {
        let (width, height) = (self.width as usize, self.height as usize);
        // Crop::new already checks that the dimensions match the pixel count.
        if width > MAX_DIMENSION || height > MAX_DIMENSION {
            return Err(Failure::InvalidCrop);
        }
        let unchanged = |reason| Deskewed {
            pixels: Cow::Borrowed(self.pixels),
            height: self.height,
            slope: 0,
            reason,
        };
        let (slope, reason) = estimate::estimate(self.pixels, width, height);
        if slope == 0 {
            return Ok(unchanged(reason));
        }

        let end = q(slope, width - 1);
        let output_height = height + end.unsigned_abs() as usize;
        if !within_limits(width, output_height) {
            return Ok(unchanged(Reason::SizeLimit));
        }

        let base = end.max(0);
        let mut output = vec![255; width * output_height];
        for x in 0..width {
            let start = (base - q(slope, x)) as usize * width + x;
            let source = self.pixels[x..].iter().step_by(width);
            let dest = output[start..].iter_mut().step_by(width);
            for (dest, &pixel) in dest.zip(source) {
                *dest = pixel;
            }
        }
        Ok(Deskewed {
            pixels: Cow::Owned(output),
            height: output_height as u32,
            slope,
            reason,
        })
    }
}

/// Map a half-open deskewed box to the tight bounds of its contributing
/// original pixels. `width` and `height` describe the original crop.
/// Returns `None` for invalid geometry or a box covering only padding.
pub fn source_bounds(box_: Rect, width: u32, height: u32, slope: i32) -> Option<Rect> {
    let (width, height) = (width as usize, height as usize);
    if !(-MAX_SLOPE..=MAX_SLOPE).contains(&slope) || !within_limits(width, height) {
        return None;
    }
    let end = q(slope, width - 1);
    let output_height = height + end.unsigned_abs() as usize;
    let [x, y, w, h] = box_;
    let right = x.checked_add(w)?;
    let bottom = y.checked_add(h)?;
    if w == 0
        || h == 0
        || right as usize > width
        || bottom as usize > output_height
        || !within_limits(width, output_height)
    {
        return None;
    }

    let base = end.max(0);
    let (mut left, mut top, mut rightmost, mut bottommost) = (right, height as u32, x, 0);
    for col in x..right {
        let shift = base - q(slope, col as usize);
        let lo = (y as i32 - shift).max(0);
        let hi = (bottom as i32 - shift).min(height as i32);
        if lo < hi {
            left = left.min(col);
            rightmost = col + 1;
            top = top.min(lo as u32);
            bottommost = bottommost.max(hi as u32);
        }
    }
    (left < rightmost).then(|| [left, top, rightmost - left, bottommost - top])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rounding_matches_python_for_negative_displacements() {
        assert_eq!(q(100, 5), 1);
        assert_eq!(q(-100, 5), 0);
        assert_eq!(q(-100, 6), -1);
        assert_eq!(q(-100, 15), -1);
    }

    #[test]
    fn source_bounds_exclude_padding_for_both_slope_signs() {
        assert_eq!(
            source_bounds([0, 0, 20, 1], 20, 10, 120),
            Some([13, 0, 7, 1])
        );
        assert_eq!(
            source_bounds([0, 0, 20, 1], 20, 10, -120),
            Some([0, 0, 5, 1])
        );
        assert_eq!(source_bounds([0, 0, 4, 1], 20, 10, 120), None);
    }

    #[test]
    fn source_bounds_reject_invalid_geometry() {
        assert_eq!(source_bounds([u32::MAX, 0, 1, 1], 20, 10, 0), None);
        assert_eq!(source_bounds([0, 11, 1, 2], 20, 10, 120), None);
        assert_eq!(source_bounds([0, 0, 1, 1], 20, 10, i32::MIN), None);
        assert_eq!(source_bounds([0, 0, 1, 1], 20, 10_000, 120), None);
        assert_eq!(source_bounds([0, 0, 1, 1], 4_000, 1_000, 120), None);
    }
}
