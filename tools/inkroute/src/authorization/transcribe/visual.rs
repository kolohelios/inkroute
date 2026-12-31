use crate::{
    execution::{padded_size, Frame, PADDING},
    png::Page,
    structure::Box4,
    MAX_PIXELS,
};
use std::collections::VecDeque;

const INK: u8 = 16;

/// The returned bounds are in source coordinates, without scaling or padding.
pub(super) fn prepare(page: &Page, [x, y, w, h]: Box4, role: &str) -> Option<Frame> {
    let (pw, ph) = (page.width as usize, page.height as usize);
    if pw.checked_mul(ph)? != page.pixels.len()
        || page.pixels.len() > MAX_PIXELS
        || w < 2
        || h < 2
        || x.checked_add(w)? > pw
        || y.checked_add(h)? > ph
    {
        return None;
    }
    let mut ink = Vec::with_capacity(w * h);
    for row in y..y + h {
        ink.extend_from_slice(&page.pixels[row * pw + x..row * pw + x + w]);
    }
    if role == "row" {
        // Grayscale closing estimates the local paper level, even on dark rows.
        let mut paper = ink.clone();
        let mut scratch = vec![0; ink.len()];
        extrema(&paper, &mut scratch, w, 1, true);
        extrema(&scratch, &mut paper, h, w, true);
        extrema(&paper, &mut scratch, w, 1, false);
        extrema(&scratch, &mut paper, h, w, false);
        for (v, p) in ink.iter_mut().zip(paper) {
            *v = p.saturating_sub(*v);
        }
    } else {
        let paper = percentile(ink.iter().copied(), 90);
        ink.iter_mut().for_each(|v| *v = paper.saturating_sub(*v));
    }
    // Measure both directions before removing either, including intersections.
    let rows = rules(&ink, w, 1);
    let cols = rules(&ink, h, w);
    for (i, v) in ink.iter_mut().enumerate() {
        if rows[i / w] || cols[i % w] {
            *v = 0;
        }
    }
    let [l, t, r, b] = locate(&ink, w, h)?;
    let (l, t, r, b) = (
        l.saturating_sub(2),
        t.saturating_sub(2),
        (r + 2).min(w),
        (b + 2).min(h),
    );
    let bounds = [
        (x + l) as u32,
        (y + t) as u32,
        (r - l) as u32,
        (b - t) as u32,
    ];
    let [width, height] =
        padded_size([0, 0, bounds[2].checked_mul(2)?, bounds[3].checked_mul(2)?])?;
    let black = percentile(
        (t..b)
            .flat_map(|j| ink[j * w + l..j * w + r].iter().copied())
            .filter(|&v| v >= INK),
        90,
    );
    let tone = |v: u8| {
        255 - (u32::from(v.saturating_sub(6)) * 255 / u32::from(black.max(INK) - 6)).min(255)
    };
    let mut pixels = vec![255; (width * height) as usize];
    let sample = |i, j| tone(ink[j * w + i]);
    let neighbor = |p: usize, d: usize, lo: usize, hi: usize| {
        if d.is_multiple_of(2) {
            p.saturating_sub(1).max(lo)
        } else {
            (p + 1).min(hi - 1)
        }
    };
    for dy in 0..2 * (b - t) {
        let j = t + dy / 2;
        let k = neighbor(j, dy, t, b);
        let dst = (dy + PADDING as usize) * width as usize + PADDING as usize;
        for dx in 0..2 * (r - l) {
            let i = l + dx / 2;
            let n = neighbor(i, dx, l, r);
            pixels[dst + dx] =
                ((9 * sample(i, j) + 3 * (sample(n, j) + sample(i, k)) + sample(n, k) + 8) / 16)
                    as u8;
        }
    }
    Some(Frame {
        bounds,
        width,
        height,
        pixels,
    })
}

fn percentile(values: impl Iterator<Item = u8>, percent: usize) -> u8 {
    let mut histogram = [0; 256];
    let mut count = 0usize;
    for v in values {
        histogram[v as usize] += 1;
        count += 1;
    }
    let mut rank = count.saturating_sub(1) * percent / 100;
    for (v, n) in histogram.into_iter().enumerate() {
        if rank < n {
            return v as u8;
        }
        rank -= n;
    }
    0
}

fn lines(len: usize, n: usize, stride: usize) -> impl Iterator<Item = usize> {
    (0..len / n).map(move |i| if stride == 1 { i * n } else { i })
}

fn extrema(src: &[u8], dst: &mut [u8], n: usize, stride: usize, max: bool) {
    const RADIUS: usize = 8;
    let mut queue = VecDeque::<usize>::new();
    for start in lines(src.len(), n, stride) {
        let at = |i| start + i * stride;
        queue.clear();
        let mut next = 0;
        for i in 0..n {
            while queue.front().is_some_and(|&j| j + RADIUS < i) {
                queue.pop_front();
            }
            while next < n && next <= i + RADIUS {
                while queue
                    .back()
                    .is_some_and(|&j| (src[at(j)] < src[at(next)]) == max)
                {
                    queue.pop_back();
                }
                queue.push_back(next);
                next += 1;
            }
            dst[at(i)] = src[at(queue[0])];
        }
    }
}

fn rules(ink: &[u8], n: usize, stride: usize) -> Vec<bool> {
    let mut mask: Vec<_> = lines(ink.len(), n, stride)
        .map(|s| n >= 12 && (0..n).filter(|i| ink[s + i * stride] >= INK).count() * 4 >= n * 3)
        .collect();
    // Only erase thin runs; broad dark areas are not table rules.
    for run in mask.split_mut(|v| !*v) {
        if run.len() > 2 {
            run.fill(false);
        }
    }
    mask
}

fn locate(ink: &[u8], w: usize, h: usize) -> Option<Box4> {
    let mut seen = vec![false; ink.len()];
    let mut points = Vec::new();
    let (mut bounds, mut count, mut shaped) = ([w, h, 0, 0], 0, false);
    for i in 0..ink.len() {
        if seen[i] || ink[i] < INK {
            continue;
        }
        points.clear();
        points.push(i);
        seen[i] = true;
        let [mut l, mut t, mut r, mut b] = [w, h, 0, 0];
        let mut cursor = 0;
        while cursor < points.len() {
            let (x, y) = (points[cursor] % w, points[cursor] / w);
            cursor += 1;
            l = l.min(x);
            t = t.min(y);
            r = r.max(x + 1);
            b = b.max(y + 1);
            for j in y.saturating_sub(1)..=(y + 1).min(h - 1) {
                for k in x.saturating_sub(1)..=(x + 1).min(w - 1) {
                    let p = j * w + k;
                    if !seen[p] && ink[p] >= INK {
                        seen[p] = true;
                        points.push(p);
                    }
                }
            }
        }
        let (a, d, size) = (r - l, b - t, points.len());
        if size < 5 || a < 2 || d < 3 || a > 8 * d || d > 8 * a {
            continue;
        }
        let diagonal = |reverse| {
            points.iter().all(|&p| {
                let x = if reverse { r - 1 - p % w } else { p % w - l };
                (x * (d - 1)).abs_diff((p / w - t) * (a - 1)) < a.max(d)
            })
        };
        if diagonal(false) || diagonal(true) {
            continue;
        }
        let perimeter = 2 * (a + d) - 4;
        let edge = points
            .iter()
            .filter(|&&p| p % w == l || p % w + 1 == r || p / w == t || p / w + 1 == b)
            .count();
        let solid = size * 5 >= a * d * 4;
        if !solid && edge * 10 >= perimeter * 9 && edge * 5 >= size * 4 {
            continue;
        }
        shaped |= !solid;
        count += 1;
        bounds = [
            bounds[0].min(l),
            bounds[1].min(t),
            bounds[2].max(r),
            bounds[3].max(b),
        ];
    }
    (shaped || count >= 2).then_some(bounds)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn page(f: impl Fn(u32, u32) -> u8) -> Page {
        Page {
            width: 40,
            height: 24,
            pixels: (0..24)
                .flat_map(|y| {
                    (0..40).map({
                        let f = &f;
                        move |x| f(x, y)
                    })
                })
                .collect(),
        }
    }

    #[test]
    fn localizes_at_each_edge_without_reading_outside() {
        for (gx, gy) in [(5, 4), (29, 4), (5, 15), (29, 15)] {
            let make = |outside| {
                page(|x, y| {
                    if !(5..35).contains(&x) || !(4..20).contains(&y) {
                        outside
                    } else if (gx..gx + 6).contains(&x)
                        && (gy..gy + 5).contains(&y)
                        && (x == gx || y == gy + 2)
                    {
                        40
                    } else {
                        230
                    }
                })
            };
            let f = prepare(&make(0), [5, 4, 30, 16], "text").unwrap();
            assert_eq!(
                f.bounds,
                [
                    if gx == 5 { 5 } else { 27 },
                    if gy == 4 { 4 } else { 13 },
                    8,
                    7
                ]
            );
            assert_eq!(
                f.pixels,
                prepare(&make(255), [5, 4, 30, 16], "text").unwrap().pixels
            );
            assert_eq!([f.width, f.height], [16 + 2 * PADDING, 14 + 2 * PADDING]);
            assert!(f.pixels.iter().any(|&v| v > 0 && v < 255));
            for (i, &v) in f.pixels.iter().enumerate() {
                let (x, y) = (i as u32 % f.width, i as u32 / f.width);
                if x < PADDING || y < PADDING || x >= f.width - PADDING || y >= f.height - PADDING {
                    assert_eq!(v, 255);
                }
            }
        }
    }

    #[test]
    fn dark_uneven_row_with_rules() {
        let p = page(|x, y| {
            let paper = 75 + x as u8 + y as u8 / 2;
            if y <= 1 || x == 4 {
                18
            } else if (12..19).contains(&x) && (8..15).contains(&y) && (x == 12 || y == 11) {
                paper - 32
            } else {
                paper
            }
        });
        assert_eq!(
            prepare(&p, [0, 0, 40, 24], "row").unwrap().bounds,
            [10, 6, 11, 11]
        );
    }

    #[test]
    fn declines_non_ink_and_invalid_or_oversize_regions() {
        for p in [
            page(|_, _| 88),
            page(|x, y| if x % 5 == 0 && y % 5 == 0 { 0 } else { 200 }),
            page(|x, y| if x == 7 || y == 8 { 30 } else { 100 }),
            page(|x, y| if x == y + 2 { 30 } else { 100 }),
            page(|x, y| {
                if (9..20).contains(&x) && (6..17).contains(&y) {
                    40
                } else {
                    230
                }
            }),
            page(|x, y| {
                if (9..20).contains(&x)
                    && (6..17).contains(&y)
                    && (x == 9 || x == 19 || y == 6 || y == 16)
                {
                    40
                } else {
                    230
                }
            }),
        ] {
            for role in ["row", "text"] {
                assert!(prepare(&p, [0, 0, 40, 24], role).is_none());
            }
        }
        let mut p = page(|_, _| 255);
        for bounds in [
            [0, 0, 0, 24],
            [0, 0, 40, 25],
            [39, 0, 2, 4],
            [usize::MAX, 0, 2, 4],
        ] {
            assert!(prepare(&p, bounds, "row").is_none());
        }
        p.pixels.pop();
        assert!(prepare(&p, [0, 0, 40, 24], "text").is_none());
        let mut large = Page {
            width: 1024,
            height: 1024,
            pixels: vec![255; 1024 * 1024],
        };
        for (x, y) in [(2, 2), (1016, 1017)] {
            for i in 0..5 {
                large.pixels[(y + i) * 1024 + x] = 0;
                large.pixels[y * 1024 + x + i] = 0;
            }
        }
        assert!(prepare(&large, [0, 0, 1024, 1024], "text").is_none());
    }
}
