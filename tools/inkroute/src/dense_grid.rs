//! Experimental geometry only. No recognition workers or template inputs.
use crate::{png::Page, MAX_PIXELS};
use serde::Serialize;

#[derive(Serialize, Debug)]
pub struct Grid {
    pub version: u8,
    pub width: u32,
    pub height: u32,
    pub drift: i32,
    pub lean: i32,
    pub horizontal: Vec<i32>,
    pub vertical: Vec<i32>,
    pub rows: Vec<[i32; 4]>,
    pub writing: Vec<[i32; 4]>,
}

// Each sampled column votes for thin lines by contrast on both sides.
// Transpose the analysis (not the image) to find vertical separators.
fn rules(page: &Page, transpose: bool) -> (i32, Vec<i32>) {
    let (w, h) = (page.width as i32, page.height as i32);
    let (along, across) = if transpose { (h, w) } else { (w, h) };
    let pixel = |x: i32, y: i32| {
        let index = if transpose { x * w + y } else { y * w + x };
        page.pixels[index as usize]
    };
    let mut votes = Vec::new();
    let mut samples = 0;
    for x in (along / 20..along - along / 20).step_by((along as usize).div_ceil(256)) {
        samples += 1;
        for y in 4..across - 4 {
            if [x - 2, x, x + 2]
                .into_iter()
                .filter(|&u| pixel(u, y).saturating_add(14) < pixel(u, y - 4).min(pixel(u, y + 4)))
                .count()
                >= 2
            {
                votes.push((x, y));
            }
        }
    }
    let limit = (along / 20).min(64);
    let mut best = (0u64, 0, Vec::new());
    for d in -limit..=limit {
        let mut counts = vec![0u32; across as usize];
        for &(x, y) in &votes {
            let offset = (d * x + (along - 1) / 2).div_euclid(along - 1);
            if let Some(n) = counts.get_mut((y - offset) as usize) {
                *n += 1;
            }
        }
        let score = counts
            .iter()
            .map(|&n| u64::from(n.saturating_sub(samples / 10)).pow(2))
            .sum();
        if (score, -d.abs()) > (best.0, -i32::abs(best.1)) {
            best = (score, d, counts);
        }
    }
    let (_, drift, counts) = best;
    let mut peaks: Vec<_> = (0..counts.len())
        .filter(|&i| counts[i] * 100 >= samples * if transpose { 38 } else { 18 })
        .collect();
    peaks.sort_by_key(|&i| std::cmp::Reverse(counts[i]));
    let mut positions = Vec::new();
    for i in peaks {
        if positions.iter().all(|p: &i32| (p - i as i32).abs() > 5) {
            positions.push(i as i32);
            if positions.len() > 129 {
                return (drift, Vec::new());
            }
        }
    }
    positions.sort_unstable();
    (drift, positions)
}

// Longest greedy train across candidate starts and pitches. Skip distracting
// peaks, never invent a rule. Ties prefer smaller pitch, then earlier start.
fn regular(lines: &[i32]) -> Vec<i32> {
    let mut best = Vec::new();
    for pitch in 12..=160 {
        for (start, &y) in lines.iter().enumerate() {
            let mut train = vec![y];
            let mut rest = &lines[start + 1..];
            let mut target = y + pitch;
            while let Some((i, &next)) = rest
                .iter()
                .enumerate()
                .take_while(|(_, p)| **p <= target + pitch / 6)
                .min_by_key(|(_, p)| (**p - target).abs())
            {
                if next < target - pitch / 6 {
                    break;
                }
                train.push(next);
                rest = &rest[i + 1..];
                target = next + pitch;
            }
            if train.len() >= 6 && train.len() > best.len() {
                best = train;
            }
        }
    }
    best
}

/// Propose grid geometry without executing recognition workers.
///
/// Supply tightly packed, row-major grayscale with one byte per pixel and at
/// most 4,194,304 pixels. Invalid input or dimensions below 96 yield no proposals.
pub fn detect(page: &Page) -> Grid {
    let mut grid = Grid {
        version: 1,
        width: page.width,
        height: page.height,
        drift: 0,
        lean: 0,
        writing: vec![],
        horizontal: vec![],
        vertical: vec![],
        rows: vec![],
    };
    let area = u64::from(page.width) * u64::from(page.height);
    if page.width < 96
        || page.height < 96
        || area > MAX_PIXELS as u64
        || area != page.pixels.len() as u64
    {
        return grid;
    }
    let (w, h) = (page.width as i32, page.height as i32);
    let (drift, lines) = rules(page, false);
    let bands = regular(&lines);
    if bands.is_empty() {
        return grid;
    }
    let (lean, columns) = rules(page, true);
    let columns: Vec<_> = columns
        .into_iter()
        .map(|x| x + lean / 2)
        .filter(|x| (0..w).contains(x))
        .collect();
    if columns.len() < 3 {
        return grid;
    }
    let left = columns[0];
    let right = columns[columns.len() - 1];
    if (right - left) * 2 < w {
        return grid;
    }
    grid.drift = drift;
    grid.lean = lean;
    grid.vertical = columns;
    grid.horizontal = bands;
    // Project onto the span between outer mid-height separators. Keep both
    // interpretations; a printed rule can be a delimiter or a baseline.
    let window = |a: i32, b: i32| {
        let top = (a + drift.min(0)).max(0);
        let bottom = (b + drift.max(0)).min(h);
        [left, top, right - left, bottom - top]
    };
    for pair in grid.horizontal.windows(2) {
        let (a, b) = (pair[0], pair[1]);
        let gap = b - a;
        grid.rows.push(window(a, b));
        grid.writing.push(window(b - 3 * gap / 4, b + gap / 2));
    }
    grid
}

#[cfg(test)]
mod tests {
    use super::*;

    fn paper(drift: i32, columns: &[usize], rows: &[usize]) -> Page {
        let mut pixels = vec![163; 320 * 256];
        for (i, v) in pixels.iter_mut().enumerate() {
            let (x, y) = (i % 320, i / 320);
            let offset = (drift * x as i32 + 159).div_euclid(319);
            if rows.iter().any(|&a| y as i32 == a as i32 + offset) || columns.contains(&x) {
                *v = 95;
            }
        }
        Page {
            width: 320,
            height: 256,
            pixels,
        }
    }
    const COLUMNS: &[usize] = &[12, 66, 134, 305];
    const ROWS: &[usize] = &[35, 65, 95, 125, 155, 185, 215];

    #[test]
    fn tilted_rules_give_two_distinct_source_windows() {
        for drift in [-9, 0, 9] {
            let g = detect(&paper(drift, COLUMNS, ROWS));
            assert_eq!(g.drift, drift);
            assert_eq!(g.horizontal, [35, 65, 95, 125, 155, 185, 215]);
            assert_eq!(g.vertical, [12, 66, 134, 305]);
            assert_eq!(g.rows[0], [12, 35 + drift.min(0), 293, 30 + drift.abs()]);
            assert_eq!(g.writing[0], [12, 43 + drift.min(0), 293, 37 + drift.abs()]);
        }
    }

    #[test]
    fn malformed_page_yields_no_grid() {
        let mut page = paper(0, COLUMNS, ROWS);
        page.pixels.clear();
        let g = detect(&page);
        assert!(g.horizontal.is_empty() && g.vertical.is_empty() && g.rows.is_empty());
    }

    #[test]
    fn no_table_from_plain_paper_ruling_alone_or_incomplete_forms() {
        for page in [
            paper(0, &[], &[]),
            paper(0, &[], ROWS),
            paper(0, COLUMNS, &ROWS[..5]),
            paper(0, &[12, 28, 44], ROWS),
        ] {
            let g = detect(&page);
            assert!(g.horizontal.is_empty() && g.rows.is_empty() && g.writing.is_empty());
        }
    }

    #[test]
    fn blank_graph_paper_also_proposes_bands_not_records() {
        let columns: Vec<_> = (10..320).step_by(25).collect();
        let rows: Vec<_> = (10..256).step_by(25).collect();
        let grid = detect(&paper(0, &columns, &rows));
        assert_eq!(grid.rows.len(), rows.len() - 1);
    }

    #[test]
    fn distractors_are_skipped_but_missing_rules_are_not_invented() {
        let lines = [15, 45, 61, 75, 105, 135, 165, 225];
        assert_eq!(regular(&lines), [15, 45, 75, 105, 135, 165]);
    }
}
