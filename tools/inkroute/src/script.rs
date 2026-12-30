//! Conservative, pixel-only routing for a single text line.

use serde::Serialize;

use crate::Crop;

mod paths;

use paths::Rows;

const MAX_SLOPE: i32 = 125;
const SLOPE_STEP: usize = 5;
const ZERO_INDEX: usize = MAX_SLOPE as usize / SLOPE_STEP;
const SLOPE_COUNT: usize = 2 * ZERO_INDEX + 1;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    Print,
    CursiveLine,
    Unknown,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Reason {
    UnsupportedSize,
    TooSmall,
    InsufficientInk,
    WeakStrokes,
    AmbiguousSlant,
    FewStrokes,
    UprightStrokes,
    InclinedStrokes,
    UncertainSlant,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct Classification {
    pub kind: Kind,
    pub reason: Reason,
    /// Horizontal displacement per 100 rows; positive slopes lean right down the page.
    pub slant: Option<i32>,
}

fn unknown(reason: Reason) -> Classification {
    Classification {
        kind: Kind::Unknown,
        reason,
        slant: None,
    }
}

fn quantile(hist: &[usize; 256], mut rank: usize) -> i32 {
    for (value, &count) in hist.iter().enumerate() {
        if rank < count {
            return value as i32;
        }
        rank -= count;
    }
    255
}

fn slopes() -> impl Iterator<Item = i32> {
    (-MAX_SLOPE..=MAX_SLOPE).step_by(SLOPE_STEP)
}

impl Crop<'_> {
    /// Classify one tightly cropped line by stroke inclination, not handwriting identity.
    pub fn classify_script(&self) -> Classification {
        // Crop::new bounds both dimensions and their product by MAX_PIXELS.
        let (width, height) = (self.width as usize, self.height as usize);
        let size = self.pixels.len();
        if height > 4 * width {
            return unknown(Reason::UnsupportedSize);
        }
        if width < 8 || height < 9 {
            return unknown(Reason::TooSmall);
        }

        let mut hist = [0; 256];
        for &pixel in self.pixels {
            hist[usize::from(pixel)] += 1;
        }
        let paper = quantile(&hist, size * 4 / 5);
        let ink = quantile(&hist, size / 20);
        let threshold = paper - ((paper - ink) / 3).max(3);
        let rows = Rows::new(width, self.pixels, threshold);
        let height = rows.height();
        let area = rows.area();
        if height < 9 || area < 24 || area * 10 > 8 * width * height {
            return unknown(Reason::InsufficientInk);
        }

        // Short paths fit x-height strokes; longer paths reward persistent stems.
        let short = (height / 13).max(2);
        let long = (height / 9).max(short + 1);
        let mut scores = [0; SLOPE_COUNT];
        let (mut best, mut peak) = (-MAX_SLOPE, 0);
        for (slope, score) in slopes().zip(&mut scores) {
            *score = rows.count(short, slope) + rows.count(long, slope);
            // Prefer smaller magnitudes, keeping the first slope on an exact tie.
            if (*score, -slope.abs()) > (peak, -best.abs()) {
                (best, peak) = (slope, *score);
            }
        }
        if peak < (area / 14).max(9) {
            return unknown(Reason::WeakStrokes);
        }

        // Nearby shears can quantize to identical paths; look for another direction.
        // Each score is at most twice the ink area, so scaled comparisons fit in usize.
        let magnitude = best.abs();
        if slopes().zip(scores).any(|(slope, score)| {
            ((slope - best).abs() >= 25
                || (slope.abs() >= 10 && magnitude >= 10 && slope * best < 0))
                && score * 100 >= 90 * peak
        }) {
            return unknown(Reason::AmbiguousSlant);
        }
        if rows.bands(short, best) < 3 {
            return unknown(Reason::FewStrokes);
        }

        let upright = scores[ZERO_INDEX] * 100;
        let (kind, reason) = if magnitude <= 5 && upright >= 90 * peak {
            (Kind::Print, Reason::UprightStrokes)
        } else if (10..MAX_SLOPE).contains(&magnitude) && upright <= 85 * peak {
            (Kind::CursiveLine, Reason::InclinedStrokes)
        } else {
            (Kind::Unknown, Reason::UncertainSlant)
        };
        Classification {
            kind,
            reason,
            slant: Some(best),
        }
    }
}
