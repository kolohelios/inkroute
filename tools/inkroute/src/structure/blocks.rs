//! Coarse connected components of sustained chroma and broad tonal variation.
use super::{Box4, Report};

pub(super) fn visit(mut mask: Vec<bool>, w: usize, mut component: impl FnMut(Box4, usize)) {
    let h = mask.len().checked_div(w).unwrap_or(0);
    for seed in 0..mask.len() {
        if !mask[seed] {
            continue;
        }
        let mut stack = vec![seed];
        mask[seed] = false;
        let (mut left, mut top, mut right, mut bottom, mut area) = (w, h, 0, 0, 0);
        while let Some(i) = stack.pop() {
            let (x, y) = (i % w, i / w);
            area += 1;
            left = left.min(x);
            top = top.min(y);
            right = right.max(x + 1);
            bottom = bottom.max(y + 1);
            for (dx, dy) in [(0, -1), (0, 1), (1, 0), (-1, 0)] {
                let (u, v) = (x.wrapping_add_signed(dx), y.wrapping_add_signed(dy));
                if u < w && v < h && std::mem::take(&mut mask[v * w + u]) {
                    stack.push(v * w + u);
                }
            }
        }
        component([left, top, right - left, bottom - top], area);
    }
}

fn components(out: &mut Report, mask: Vec<bool>, step: usize, kind: &'static str) {
    let (w, h) = (out.width / step, out.height / step);
    visit(mask, w, |[left, top, width, height], area| {
        let (right, bottom) = (left + width, top + height);
        let size = width * height;
        if area * 250 < w * h
            || area * 2 < size
            || (kind == "shape" && (width + 4) * (height + 4) * 10 > w * h * 9)
            || width.min(height) * step < 24
        {
            return;
        }
        let pad = if kind == "shape" { 2 } else { 0 };
        let x = left.saturating_sub(pad) * step;
        let y = top.saturating_sub(pad) * step;
        out.push(
            kind,
            [
                x,
                y,
                ((right + pad) * step).min(out.width) - x,
                ((bottom + pad) * step).min(out.height) - y,
            ],
        );
    });
}

pub(super) fn color_tiles(w: usize, h: usize, rgb: &[u8], threshold: u32) -> Vec<bool> {
    let (cols, rows) = (w / 4, h / 4);
    let mut color = vec![false; cols * rows];
    for (i, flag) in color.iter_mut().enumerate() {
        let start = 4 * (i / cols * w + i % cols);
        let mut sums = [0u32; 3];
        for y in 0..4 {
            for x in 0..4 {
                for c in 0..3 {
                    sums[c] += u32::from(rgb[3 * (start + y * w + x) + c]);
                }
            }
        }
        let [r, g, b] = sums;
        *flag = r.max(g).max(b) - r.min(g).min(b) > 16 * threshold;
    }
    color
}

pub(super) fn find(out: &mut Report, rgb: &[u8], gray: &[u8]) {
    let (w, h) = (out.width, out.height);
    let (cols, rows) = (w / 4, h / 4);
    let color = color_tiles(w, h, rgb, 17);
    // Suppress thin connecting strokes for localization only.
    let mut core = vec![false; color.len()];
    for y in 2..rows.saturating_sub(2) {
        for x in 2..cols.saturating_sub(2) {
            let hits = (y - 2..=y + 2)
                .map(|j| {
                    color[j * cols + x - 2..=j * cols + x + 2]
                        .iter()
                        .filter(|&&v| v)
                        .count()
                })
                .sum::<usize>();
            core[y * cols + x] = hits >= 22;
        }
    }
    components(out, core, 4, "shape");
    // Broad local tone occupancy is only a texture cue, not a photograph label.
    let mut texture = vec![false; (w / 16) * (h / 16)];
    for (i, flag) in texture.iter_mut().enumerate() {
        let start = 16 * (i / (w / 16) * w + i % (w / 16));
        let mut hist = [0u16; 16];
        for y in 0..16 {
            for &v in &gray[start + y * w..start + y * w + 16] {
                hist[(v / 16) as usize] += 1;
            }
        }
        *flag = hist.iter().filter(|&&n| n >= 5).count() >= 7 && hist.iter().all(|&n| n < 100);
    }
    components(out, texture, 16, "texture");
}
