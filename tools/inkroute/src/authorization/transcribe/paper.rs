//! A tinted sheet can be mistaken for a single filled diagram node. Look
//! inside it for recurring horizontal concentrations of broken dark strokes.
//! Keep the original node and bands: this is an additional hypothesis only.
use super::{Box4, Page};

pub(super) fn lines(page: &Page, [left, top, width, height]: Box4) -> Vec<Box4> {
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
        return vec![];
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
        return vec![];
    }
    let dark = |v: u8| v < paper - 55;
    let mut sums = vec![0usize];
    for r in 0..h {
        let mut runs = 0;
        let mut ink = 0;
        let mut last = false;
        for &v in row(r) {
            let on = dark(v);
            runs += usize::from(on && !last);
            ink += usize::from(on);
            last = on;
        }
        let score = if runs >= 5 && ink * 2 < w { ink } else { 0 };
        sums.push(sums[r] + score);
    }
    // Smooth at stroke scale. Keep a local maximum only when at least
    // 5% of its strip is ink and it beats the surrounding mean by 50%.
    let radius = (w / 220).max(1);
    let span = (w / 32).max(8);
    let score = |r: usize| sums[r + radius + 1] - sums[r - radius];
    let mut peaks = vec![];
    for r in span..h.saturating_sub(span) {
        let local = score(r);
        let total = sums[r + span + 1] - sums[r - span];
        if local * 20 < w * (2 * radius + 1)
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
        return vec![];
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
        return vec![];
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
        let t = r.saturating_sub(pitch * 2 / 3);
        let bottom = (r + pitch / 3 + 1).min(h);
        windows.push([x + l, y + t, right - l, bottom - t]);
    }
    if windows.len() < 6 {
        windows.clear();
    }
    windows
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
