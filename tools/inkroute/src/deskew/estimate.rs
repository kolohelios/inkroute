use super::{q, Reason, MAX_SLOPE};

const MAX_COLUMNS: usize = 128;
const MAX_EDGES: usize = 32_768;

pub(super) fn estimate(pixels: &[u8], width: usize, height: usize) -> (i32, Reason) {
    let insufficient = (0, Reason::InsufficientEvidence);
    let columns = width.min(MAX_COLUMNS);
    if columns < 24 {
        return insufficient;
    }

    // Sample one bottom edge per vertical ink run, not one vote per pixel.
    let mut samples = Vec::with_capacity(columns);
    let mut edges = 0;
    for i in 0..columns {
        let left = i * width / columns;
        let right = (i + 1) * width / columns;
        let x = left + (right - left) * ((73 * i + 37) % 128) / 128;
        let mut rows = Vec::new();
        let mut in_run = false;
        for (y, pixel) in pixels[x..]
            .iter()
            .step_by(width)
            .copied()
            .chain(std::iter::once(255))
            .enumerate()
        {
            let ink = pixel <= 0xcf;
            if in_run && !ink {
                if edges == MAX_EDGES {
                    return insufficient;
                }
                rows.push(y - 1);
                edges += 1;
            }
            in_run = ink;
        }
        if !rows.is_empty() {
            samples.push((x, rows));
        }
    }
    if samples.len() < columns / 4 || edges < columns / 2 {
        return insufficient;
    }

    let shift = |slope, end: i32, x| (end.max(0) - q(slope, x)) as usize;
    // Each column contributes at most once to any shifted row.
    let mut counts = Vec::<u8>::with_capacity(height + q(MAX_SLOPE, width - 1) as usize);
    let profile = |slope, counts: &mut Vec<u8>| {
        let end = q(slope, width - 1);
        counts.clear();
        counts.resize(height + end.unsigned_abs() as usize, 0);
        for (x, rows) in &samples {
            let offset = shift(slope, end, *x);
            for &y in rows {
                counts[y + offset] += 1;
            }
        }
    };

    let mut scores = [0; (2 * MAX_SLOPE + 1) as usize];
    let slopes = -MAX_SLOPE..=MAX_SLOPE;
    let mut best = 0;
    let mut best_score = 0;
    let key = |slope: i32, score| (score, -slope.abs(), -slope);
    for (slope, slot) in slopes.clone().zip(&mut scores) {
        profile(slope, &mut counts);
        let mut previous = 0;
        let mut score = 0;
        for &count in &counts {
            let count = u64::from(count);
            score += count * (count + previous);
            previous = count;
        }
        *slot = score;
        if key(slope, score) > key(best, best_score) {
            (best, best_score) = (slope, score);
        }
    }

    let end = q(best, width - 1);
    let tilted = best.abs() > 12 && end.abs() > 1;
    if tilted {
        let separation = 12.max(3000_usize.div_ceil(width - 1)) as u32;
        if 100 * best_score < 112 * scores[MAX_SLOPE as usize]
            || slopes.zip(scores).any(|(slope, score)| {
                slope.abs_diff(best) >= separation && 100 * best_score < 104 * score
            })
        {
            return insufficient;
        }
    }

    profile(best, &mut counts);
    let threshold = 5.max(columns / 9) as u8;
    let mut peaks: Vec<_> = (0..counts.len())
        .filter(|&y| counts[y] >= threshold)
        .collect();
    if tilted {
        // Shifts are monotone in sample order. At a given peak, equal shifts
        // mean equal source rows, so their votes can be counted consecutively.
        let mut votes = vec![(usize::MAX, 0_u8, 0_u8); counts.len()];
        for (x, rows) in &samples {
            let offset = shift(best, end, *x);
            for &y in rows {
                let bin = y + offset;
                if counts[bin] >= threshold {
                    let (last, current, max) = &mut votes[bin];
                    if *last != offset {
                        (*last, *current) = (offset, 0);
                    }
                    *current += 1;
                    *max = (*max).max(*current);
                }
            }
        }
        peaks.retain(|&y| 5 * u16::from(votes[y].2) <= 4 * u16::from(counts[y]));
    }

    // Explicit row tie-break matches Python's stable descending count sort.
    peaks.sort_unstable_by_key(|&y| (std::cmp::Reverse(counts[y]), y));
    let mut bands = Vec::with_capacity(3);
    for y in peaks {
        if bands.iter().all(|&other| y.abs_diff(other) >= 6) {
            bands.push(y);
            if bands.len() == 3 {
                return if tilted {
                    (best, Reason::Corrected)
                } else {
                    (0, Reason::NoSkew)
                };
            }
        }
    }
    insufficient
}
