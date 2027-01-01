//! A tinted sheet can be mistaken for a single filled diagram node. Look
//! inside it for recurring horizontal concentrations of broken dark strokes.
//! Keep the original node and bands: this is an additional hypothesis only.
use super::{Box4, Page};

#[derive(Default)]
pub(super) struct Projection {
    pub windows: Vec<Box4>,
    pub interior: Option<Box4>,
}

pub(super) fn lines(page: &Page, bounds: Box4) -> Vec<Box4> {
    project(page, bounds, false).windows
}

// Broken ink ridges can look like form rules or disconnected fragments.
// Only reconsider these layouts when the page shows a sustained column of
// broad writing, without repeated straight or dashed rules through it.
pub(super) fn manuscript(page: &Page) -> Projection {
    let w = page.width as usize;
    let result = project(page, [0, 0, w, page.height as usize], true);
    let windows = &result.windows;
    let broad: Vec<_> = windows.iter().filter(|b| b[2] * 3 >= w).collect();
    if broad.len() < 8 || broad.len() * 2 < windows.len() {
        return Projection::default();
    }
    // At least three quarters of broad windows must cross a common column.
    if !broad.iter().any(|b| {
        broad
            .iter()
            .filter(|r| r[0] <= b[0] && b[0] < r[0] + r[2])
            .count()
            * 4
            >= broad.len() * 3
    }) {
        return Projection::default();
    }
    result
}

// A scan edge or a header/footer rule can bracket an otherwise unruled
// sheet. Keep the old veto unless all hits lie in two opposing outer
// eighths. Never search for a convenient gap among interior form rules.
fn interior(rows: &[usize], height: usize) -> Option<std::ops::Range<usize>> {
    if rows.len() < 2 || rows[rows.len() - 1] - rows[0] <= height / 40 {
        return Some(0..height);
    }
    let edge = height / 8;
    let split = rows.partition_point(|&r| r < edge);
    if split == 0 || split == rows.len() || rows[split] < height - edge {
        return None;
    }
    Some(rows[split - 1] + 1..rows[split])
}

// A long solid stroke, or a thin isolated sequence of at least eight
// similarly spaced dashes. Look for separation on both sides of a dash
// so a run of joined letter stems is not itself treated as a rule.
fn rule(row: &[u8], above: &[u8], below: &[u8], threshold: u8) -> bool {
    let mut x = 0;
    let mut start = 0;
    let mut previous = 0;
    let mut period = 0;
    let mut length = 0;
    let mut count = 0;
    while x < row.len() {
        if row[x] >= threshold {
            x += 1;
            continue;
        }
        let left = x;
        while x < row.len() && row[x] < threshold {
            x += 1;
        }
        let width = x - left;
        if width * 5 >= row.len() {
            return true;
        }
        if width < 3 || (left..x).any(|i| above[i] < threshold || below[i] < threshold) {
            count = 0;
            continue;
        }
        let step = left - previous;
        if count == 0 || width.abs_diff(length) > 1 || (count >= 2 && step.abs_diff(period) > 1) {
            count = 0;
            start = left;
            length = width;
        } else if count == 1 {
            period = step;
        }
        previous = left;
        count += 1;
        if count >= 8 && (x - start) * 5 >= row.len() {
            return true;
        }
    }
    false
}

fn project(page: &Page, [left, top, width, height]: Box4, manuscript: bool) -> Projection {
    let stride = page.width as usize;
    if left > stride
        || width > stride - left
        || top > page.height as usize
        || height > page.height as usize - top
        || page.pixels.len() != stride * page.height as usize
        || width < 240
        || height < 240
        || width * 5 < stride * 4
        || height * 5 < page.height as usize * 4
    {
        return Projection::default();
    }
    let inset = width.min(height) / 40;
    let (x, y, w, h) = (
        left + inset,
        top + inset,
        width - 2 * inset,
        height - 2 * inset,
    );
    let row = |r: usize| &page.pixels[(y + r) * stride + x..(y + r) * stride + x + w];
    let mut hist = [0usize; 256];
    for r in 0..h {
        for &p in row(r) {
            hist[p as usize] += 1;
        }
    }
    let mut count = 0;
    let paper = hist
        .iter()
        .position(|n| {
            count += n;
            count * 2 >= w * h
        })
        .unwrap_or(0) as u8;
    if paper < 128 {
        return Projection::default();
    }
    let dark = |v: u8| v < paper - 55;
    let mut sums = vec![0usize];
    let mut rules = vec![];
    for r in 0..h {
        let mut runs = 0;
        let mut ink = 0;
        let mut last = false;
        let margin = (w / 200).max(3);
        if manuscript
            && rule(
                row(r),
                row(r.saturating_sub(margin)),
                row((r + margin).min(h - 1)),
                paper - 35,
            )
        {
            rules.push(r);
        }
        for &v in row(r) {
            let on = dark(v);
            runs += usize::from(on && !last);
            ink += usize::from(on);
            last = on;
        }
        let score = if runs >= 5 && ink * 2 < w { ink } else { 0 };
        sums.push(sums[r] + score);
    }
    let Some(body) = interior(&rules, h) else {
        return Projection::default();
    };
    // Smooth at stroke scale. Keep a local maximum only when at least
    // 5% of its strip is ink (1/32 for a manuscript column with the
    // additional checks above) and it beats the surrounding mean by 50%.
    let density = if manuscript { 32 } else { 20 };
    let radius = (w / 220).max(1);
    let span = (w / 32).max(8);
    let score = |r: usize| sums[r + radius + 1] - sums[r - radius];
    let mut peaks = vec![];
    for r in body.start + span..body.end.saturating_sub(span) {
        let local = score(r);
        let total = sums[r + span + 1] - sums[r - span];
        if local * density < w * (2 * radius + 1)
            || local * (2 * span + 1) * 2 < total * (2 * radius + 1) * 3
        {
            continue;
        }
        if (r - span + radius..r + span - radius)
            .all(|k| score(k) < local || (score(k) == local && k >= r))
        {
            peaks.push(r);
        }
    }
    if !(6..=64).contains(&peaks.len()) {
        return Projection::default();
    }
    let mut gaps: Vec<_> = peaks.windows(2).map(|p| p[1] - p[0]).collect();
    gaps.sort_unstable();
    let pitch = gaps[gaps.len() / 2];
    if pitch > w / 6
        || gaps
            .iter()
            .filter(|&&g| g.abs_diff(pitch) <= pitch / 3)
            .count()
            * 2
            < gaps.len()
    {
        return Projection::default();
    }
    let mut windows = vec![];
    for r in peaks {
        // Use the strongest horizontal run of nearby stroke columns. A
        // detached page number or seal must not expand the whole crop.
        let mut start = 0;
        let mut end = 0;
        let mut best = 0..0;
        for c in 0..w {
            // A solid rule rejected in the projection must not bridge gaps.
            if !(r - radius * 2..=r + radius * 2).any(|k| sums[k + 1] != sums[k] && dark(row(k)[c]))
            {
                continue;
            }
            if end == 0 || c >= end + w / 16 {
                start = c;
            }
            end = c + 1;
            if end - start > best.len() {
                best = start..end;
            }
        }
        if best.len() < pitch * 2 {
            continue;
        }
        let l = best.start.saturating_sub(pitch / 5);
        let right = (best.end + pitch / 5).min(w);
        // The ink peak tends to be near the baseline, below the center.
        // On the whole sheet leave a fifth of the pitch between lines
        // to reduce contamination from adjacent ascenders and descenders.
        let (above, below) = if manuscript {
            (pitch / 2, pitch * 3 / 10)
        } else {
            (pitch * 2 / 3, pitch / 3)
        };
        let t = r.saturating_sub(above).max(body.start);
        let bottom = (r + below + 1).min(body.end);
        windows.push([x + l, y + t, right - l, bottom - t]);
    }
    if windows.len() < 6 {
        windows.clear();
    }
    Projection {
        windows,
        interior: (body != (0..h)).then_some([x, y + body.start, w, body.len()]),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sheet() -> Page {
        Page {
            width: 500,
            height: 800,
            pixels: vec![205; 500 * 800],
        }
    }

    #[test]
    fn opposing_rules_must_leave_the_middle_three_quarters_clear() {
        assert_eq!(interior(&[], 800), Some(0..800));
        assert_eq!(interior(&[330, 350], 800), Some(0..800));
        assert_eq!(interior(&[1, 99, 700, 799], 800), Some(100..700));
        for hits in [
            &[0, 100, 799],
            &[0, 699, 799],
            &[0, 40, 99],
            &[700, 740, 799],
        ] {
            assert_eq!(interior(hits, 800), None);
        }
    }

    #[test]
    fn manuscript_requires_a_column_not_alternating_or_ruled_blocks() {
        let full = [0, 0, 500, 800];
        let mut page = sheet();
        for (n, y) in (60..740).step_by(40).enumerate() {
            let left = if n % 2 == 0 { 30 } else { 270 };
            for row in y..y + 6 {
                for x in (left..left + 190).step_by(12) {
                    page.pixels[row * 500 + x..row * 500 + x + 5].fill(55);
                }
            }
        }
        assert_eq!(project(&page, full, true).windows.len(), 17);
        assert!(manuscript(&page).windows.is_empty());
        for y in (100..740).step_by(80) {
            for row in y..y + 6 {
                page.pixels
                    .copy_within(row * 500 + 270..row * 500 + 460, row * 500 + 30);
                page.pixels[row * 500 + 270..row * 500 + 460].fill(205);
            }
        }
        assert_eq!(manuscript(&page).windows.len(), 17);
        // One thick stroke is not two separated rules. These are fainter
        // than the projection threshold but still evidence of a form.
        for row in 80..84 {
            page.pixels[row * 500 + 30..row * 500 + 460].fill(165);
        }
        assert_eq!(manuscript(&page).windows.len(), 17);
        page.pixels[120 * 500 + 30..120 * 500 + 460].fill(165);
        assert!(manuscript(&page).windows.is_empty());
    }

    #[test]
    fn declines_blank_ruling_sparse_marks_and_small_or_invalid_frames() {
        let mut page = sheet();
        let full = [0, 0, 500, 800];
        assert!(lines(&page, full).is_empty());
        for y in (50..760).step_by(40) {
            page.pixels[y * 500 + 40..y * 500 + 460].fill(10);
        }
        assert!(lines(&page, full).is_empty());
        for y in (50..760).step_by(40) {
            for row in y + 1..y + 6 {
                for x in (40..390).step_by(14) {
                    page.pixels[row * 500 + x..row * 500 + x + 4].fill(35);
                }
                page.pixels[row * 500 + 470] = 35;
            }
        }
        let found = lines(&page, full);
        assert_eq!(found.len(), 18);
        assert!(found.iter().all(|[x, _, w, _]| x + w < 470));
        assert!(lines(&page, [0, 0, 300, 800]).is_empty());
        assert!(lines(&page, [4, 0, 500, 800]).is_empty());
        page.pixels[200 * 500..].fill(205);
        assert!(lines(&page, full).is_empty());
        page.pixels.fill(85);
        assert!(lines(&page, full).is_empty());
    }
}
