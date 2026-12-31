//! Conservative, page-local proposals for repeated hollow rectangular nodes.
use super::{Box4, Report};
use crate::png::Page;

const FLANK: usize = 5;
const GAP: usize = 4;
const SLOP: usize = 6;
const MAX_LINES: usize = 768;
const MAX_PAIRS: usize = 4096;
const MAX_BOXES: usize = 256;

// Compare against both sides of the stroke, not against absolute white.
// Similar flanks distinguish a ridge from the boundary of a solid fill.
fn ridge(gray: &[u8], rgb: &[u8], i: usize, d: usize) -> bool {
    let (a, b) = (i - d, i + d);
    let darker = |m: u8, l: u8, r: u8, contrast| {
        l.abs_diff(r) <= 24 && l.min(r).saturating_sub(m) >= contrast
    };
    darker(gray[i], gray[a], gray[b], 22)
        || (0..3).any(|c| darker(rgb[3 * i + c], rgb[3 * a + c], rgb[3 * b + c], 30))
}

#[derive(Clone, Copy)]
struct Line {
    // Inclusive interval along the stroke and inclusive band across it.
    start: usize,
    end: usize,
    first: usize,
    last: usize,
}

// Group nearly contiguous runs, then collapse nearby parallel rows of the
// same stroke. Keep the bands sorted by their first cross-axis coordinate.
fn lines(mask: &[u8], w: usize, h: usize, vertical: bool) -> Option<Vec<Line>> {
    let (length, count, min_span, bit) = if vertical {
        (h, w, 14, 2)
    } else {
        (w, h, 20, 1)
    };
    let mut bands: Vec<Line> = Vec::new();
    let mut previous: Vec<(usize, usize)> = Vec::new();
    let mut current = Vec::new();
    for cross in 0..count {
        let (mut start, mut end, mut hits) = (0, 0, 0);
        for along in 0..=length {
            if along < length {
                let i = if vertical {
                    along * w + cross
                } else {
                    cross * w + along
                };
                if mask[i] & bit != 0 {
                    if hits == 0 {
                        start = along;
                    }
                    end = along;
                    hits += 1;
                    continue;
                }
                if hits == 0 || along <= end + GAP {
                    continue;
                }
            }
            let span = end - start + 1;
            if span >= min_span && hits * 5 >= span * 4 {
                let nearby = previous.partition_point(|&(x, _)| x < start.saturating_sub(GAP));
                let band = previous[nearby..]
                    .iter()
                    .take_while(|&&(x, _)| x <= start + GAP)
                    .map(|&(_, j)| j)
                    .find(|&j| {
                        let line = bands[j];
                        line.last + 1 == cross
                            && line.start.abs_diff(start) <= GAP
                            && line.end.abs_diff(end) <= GAP
                    });
                let j = if let Some(j) = band {
                    let line = &mut bands[j];
                    line.start = line.start.min(start);
                    line.end = line.end.max(end);
                    line.last = cross;
                    j
                } else {
                    if bands.len() == MAX_LINES {
                        return None;
                    }
                    bands.push(Line {
                        start,
                        end,
                        first: cross,
                        last: cross,
                    });
                    bands.len() - 1
                };
                current.push((start, j));
            }
            hits = 0;
        }
        std::mem::swap(&mut previous, &mut current);
        current.clear();
    }
    bands.retain(|line| line.last - line.first < 2 * FLANK);
    Some(bands)
}

impl Line {
    fn spans(self, from: usize, to: usize) -> bool {
        self.start <= from + SLOP && self.end + SLOP >= to
    }
}

fn side(vertical: &[Line], x: usize, top: usize, bottom: usize) -> Option<Line> {
    let first = vertical.partition_point(|line| line.first < x.saturating_sub(2 * SLOP));
    vertical[first..]
        .iter()
        .take_while(|line| line.first <= x + SLOP)
        .filter(|line| line.last + SLOP >= x && line.spans(top, bottom))
        .filter_map(|&line| {
            let (a, b) = (line.start.abs_diff(top), line.end.abs_diff(bottom));
            // An attached connector can extend a side at one corner.
            (a.min(b) <= SLOP).then_some((line, (a.min(b), a.max(b))))
        })
        .min_by_key(|(line, ends)| (x.abs_diff((line.first + line.last) / 2), *ends))
        .map(|(line, _)| line)
}

fn overlap(a: usize, aw: usize, b: usize, bw: usize) -> usize {
    (a + aw).min(b + bw).saturating_sub(a.max(b))
}

fn intersects([x, y, w, h]: Box4, [u, v, a, b]: Box4) -> bool {
    overlap(x, w, u, a) > 0 && overlap(y, h, v, b) > 0
}

fn shared_edge([x, y, w, h]: Box4, [u, v, a, b]: Box4) -> bool {
    let (right, bottom, other_right, other_bottom) = (x + w - 1, y + h - 1, u + a - 1, v + b - 1);
    intersects([x, y, w, h], [u, v, a, b])
        && ((right.abs_diff(u).min(other_right.abs_diff(x)) <= SLOP
            && overlap(y, h, v, b) * 2 >= h.min(b))
            || (bottom.abs_diff(v).min(other_bottom.abs_diff(y)) <= SLOP
                && overlap(x, w, u, a) * 2 >= w.min(a)))
}

fn similar(a: Box4, b: Box4) -> bool {
    (2..4).all(|i| a[i].max(b[i]) * 2 <= a[i].min(b[i]) * 3)
}

fn sparse_inside(mask: &[u8], stride: usize, [x, y, w, h]: Box4) -> bool {
    let (mut marked, mut total) = (0, 0);
    for row in (y + SLOP..y + h - SLOP).step_by((h / 16).max(1)) {
        for col in (x + SLOP..x + w - SLOP).step_by((w / 16).max(1)) {
            marked += usize::from(mask[row * stride + col] != 0);
            total += 1;
        }
    }
    marked * 4 <= total
}

pub(super) fn extend(report: &mut Report, page: &Page, rgb: &[u8]) {
    let (w, h) = (page.width as usize, page.height as usize);
    let gray = &page.pixels;
    if (w, h) != (report.width, report.height)
        || !report.valid_for(gray)
        || rgb.len() != 3 * gray.len()
        || w < 24
        || h < 18
    {
        return;
    }

    enclosed(report, rgb);
    let mut mask = vec![0; gray.len()];
    let mut marked = 0;
    for y in FLANK..h - FLANK {
        for x in FLANK..w - FLANK {
            let i = y * w + x;
            mask[i] = u8::from(ridge(gray, rgb, i, FLANK * w))
                | (u8::from(ridge(gray, rgb, i, FLANK)) << 1);
            marked += usize::from(mask[i] != 0);
        }
    }
    if marked * 4 > mask.len() {
        return;
    }
    let (Some(horizontal), Some(vertical)) = (lines(&mask, w, h, false), lines(&mask, w, h, true))
    else {
        return;
    };

    let mut boxes: Vec<Box4> = Vec::new();
    let mut pairs = 0;
    for (i, top) in horizontal.iter().enumerate() {
        for bottom in &horizontal[i + 1..] {
            if bottom.first < top.last + 12 {
                continue;
            }
            // Opposite strokes may extend past a corner on account of a
            // connector. Use their common span to locate the two other sides.
            let (left, right) = (top.start.max(bottom.start), top.end.min(bottom.end));
            let (y, end_y) = (top.first, bottom.last);
            let (span, height) = ((right + 1).saturating_sub(left), end_y - y + 1);
            if span < 20 || height < 18 || span > height * 6 || height > span * 6 {
                continue;
            }
            pairs += 1;
            if pairs > MAX_PAIRS {
                return;
            }
            let (Some(l), Some(r)) = (
                side(&vertical, left, y, end_y),
                side(&vertical, right, y, end_y),
            ) else {
                continue;
            };
            if r.first <= l.last
                || r.last + 1 < l.first + 24
                || [top, bottom].iter().any(|line| {
                    line.start.abs_diff(l.last) > SLOP && line.end.abs_diff(r.first) > SLOP
                })
                // Parallel continuations through the same corners are more
                // consistent with table rails than with a stray connector.
                || (l.start + SLOP < y && r.start + SLOP < y)
                || (l.end > end_y + SLOP && r.end > end_y + SLOP)
            {
                continue;
            }
            // Reject a grid's enclosing box if a transverse stroke divides it.
            if horizontal[i + 1..]
                .iter()
                .take_while(|line| line.first < bottom.first)
                .any(|line| {
                    line.first > top.last + SLOP
                        && line.last + SLOP < bottom.first
                        && line.spans(l.last, r.first)
                })
                || vertical.iter().any(|line| {
                    line.first > l.last + SLOP
                        && line.last + SLOP < r.first
                        && line.spans(top.last, bottom.first)
                })
            {
                continue;
            }
            let bounds = [l.first, y, r.last - l.first + 1, height];
            if !sparse_inside(&mask, w, bounds)
                || boxes.iter().any(|&[x, v, width, depth]| {
                    x.abs_diff(bounds[0]) <= SLOP
                        && v.abs_diff(y) <= SLOP
                        && (x + width).abs_diff(r.last + 1) <= SLOP
                        && (v + depth).abs_diff(end_y + 1) <= SLOP
                })
            {
                continue;
            }
            if boxes.len() == MAX_BOXES {
                return;
            }
            boxes.push(bounds);
        }
    }

    // Cells can also be proposed individually. Reject neighbors sharing a
    // border before checking for repetition or filtering out filled nodes.
    let eligible: Vec<_> = boxes
        .iter()
        .enumerate()
        .filter_map(|(i, &bounds)| {
            (!boxes
                .iter()
                .enumerate()
                .any(|(j, &other)| i != j && shared_edge(bounds, other))
                && !report
                    .regions
                    .iter()
                    .any(|r| r.kind == "shape" && intersects(r.bounds, bounds)))
            .then_some(bounds)
        })
        .collect();
    for &bounds in &eligible {
        if eligible
            .iter()
            .any(|&other| !intersects(bounds, other) && similar(bounds, other))
            && !report
                .regions
                .iter()
                .any(|r| r.kind == "shape" && intersects(r.bounds, bounds))
        {
            report.push("shape", bounds);
        }
    }
}

// Thick, uneven borders can have no narrow ridges at all. Find the enclosed
// paper instead. Keep the interior as the OCR crop, not the colored edge.
fn enclosed(report: &mut Report, rgb: &[u8]) {
    let (w, h) = (report.width / 4, report.height / 4);
    let color = super::blocks::color_tiles(report.width, report.height, rgb, 32);
    let mut boxes = Vec::new();
    super::blocks::visit(
        color.iter().map(|v| !v).collect(),
        w,
        |[x, y, a, b], area| {
            if x < 2
                || y < 2
                || x + a + 2 > w
                || y + b + 2 > h
                || a < 10
                || b < 6
                || a > 6 * b
                || b > 2 * a
                || area * 4 < a * b * 3
                || area * 400 < w * h
            {
                return;
            }
            // A real colored rim should continue beyond the immediate boundary.
            // Reject small holes in lettering and cavities in a solid color field.
            let rim = |n: usize, sample: &dyn Fn(usize, usize) -> bool| {
                let support = (0..n)
                    .filter(|&i| (1..=3).filter(|&j| sample(i, j)).count() >= 2)
                    .count();
                // A single offset can land on another frame or ornament. Look
                // for paper beyond the rim at more than one distance.
                let outside = (0..n)
                    .filter(|&i| {
                        [b / 3 + 2, b / 2 + 2, b + 2]
                            .into_iter()
                            .any(|j| !sample(i, j))
                    })
                    .count();
                support * 3 >= n * 2 && outside * 2 >= n
            };
            let at = |u: usize, v: usize| u < w && v < h && color[v * w + u];
            if rim(a, &|i, j| at(x + i, y.wrapping_sub(j)))
                && rim(a, &|i, j| at(x + i, y + b + j - 1))
                && rim(b, &|i, j| at(x.wrapping_sub(j), y + i))
                && rim(b, &|i, j| at(x + a + j - 1, y + i))
            {
                boxes.push([x * 4, y * 4, a * 4, b * 4]);
            }
        },
    );
    // Shared colored walls are stronger evidence for cells than nodes. Check
    // the actual intervening tiles: closely spaced frames can have a white gap.
    let wall = |[x, y, a, b]: Box4, [u, v, c, e]: Box4| {
        let across = |lo: usize, hi: usize, start: usize, end: usize, vertical: bool| {
            if start >= end || end - start > 32 || hi.saturating_sub(lo) < 16 {
                return false;
            }
            let solid = (lo..hi)
                .step_by(4)
                .filter(|&i| {
                    (start..end).step_by(4).all(|j| {
                        let (col, row) = if vertical { (j, i) } else { (i, j) };
                        color[row / 4 * w + col / 4]
                    })
                })
                .count();
            solid * 8 >= hi - lo
        };
        across(
            y.max(v),
            (y + b).min(v + e),
            (x + a).min(u + c),
            x.max(u),
            true,
        ) || across(
            x.max(u),
            (x + a).min(u + c),
            (y + b).min(v + e),
            y.max(v),
            false,
        )
    };
    let separate: Vec<_> = boxes
        .iter()
        .copied()
        .filter(|&a| !boxes.iter().any(|&b| wall(a, b)))
        .collect();
    for &bounds in &separate {
        if separate
            .iter()
            .any(|&other| other != bounds && similar(bounds, other))
            && !report
                .regions
                .iter()
                .any(|r| r.kind == "shape" && intersects(r.bounds, bounds))
        {
            report.push_styled("shape", bounds, "framed_interior");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const BG: [u8; 3] = [231; 3];
    const INK: [u8; 3] = [48; 3];
    // Same rounded luma as BG, but a distinct blue channel.
    const COLOR: [u8; 3] = [255, 235, 148];

    struct Sheet {
        page: Page,
        rgb: Vec<u8>,
        report: Report,
    }

    impl Sheet {
        fn new() -> Self {
            Self {
                page: Page {
                    width: 200,
                    height: 150,
                    pixels: vec![BG[0]; 200 * 150],
                },
                rgb: BG.repeat(200 * 150),
                report: Report {
                    version: 1,
                    width: 200,
                    height: 150,
                    review_required: true,
                    truncated: false,
                    regions: vec![],
                },
            }
        }

        fn pixel(&mut self, x: usize, y: usize, color: [u8; 3]) {
            let i = y * self.report.width + x;
            self.rgb[3 * i..3 * i + 3].copy_from_slice(&color);
            let [r, g, b] = color.map(u32::from);
            self.page.pixels[i] = ((19595 * r + 38470 * g + 7471 * b + 32768) >> 16) as u8;
        }

        fn rect(&mut self, [x, y, w, h]: Box4, color: [u8; 3]) {
            for u in x..x + w {
                self.pixel(u, y, color);
                self.pixel(u, y + h - 1, color);
            }
            for v in y..y + h {
                self.pixel(x, v, color);
                self.pixel(x + w - 1, v, color);
            }
        }

        fn run(&mut self) -> Vec<Box4> {
            extend(&mut self.report, &self.page, &self.rgb);
            self.report
                .regions
                .iter()
                .filter(|r| r.kind == "shape")
                .map(|r| r.bounds)
                .collect()
        }
    }

    #[test]
    fn thick_rims_retain_enclosed_paper_but_not_shared_walls() {
        for (offset, expected) in [(60, 2), (40, 0)] {
            let mut s = Sheet::new();
            for y in [12, 12 + offset] {
                for i in 0..12 {
                    s.rect([24 + i, y + i, 120 - 2 * i, 52 - 2 * i], COLOR);
                }
                s.pixel(70, y + 20, INK);
            }
            enclosed(&mut s.report, &s.rgb);
            assert_eq!(s.report.regions.len(), expected);
            if expected > 0 {
                assert_eq!(s.report.regions[0].bounds, [36, 24, 96, 28]);
            }
        }
    }

    #[test]
    fn repeated_gray_and_color_outlines_with_gaps_and_connector() {
        let mut s = Sheet::new();
        let (a, b) = ([24, 20, 64, 32], [24, 92, 64, 32]);
        s.rect(a, INK);
        s.rect(b, COLOR);
        assert_eq!(s.page.pixels[92 * 200 + 30], BG[0]);
        for x in 37..41 {
            s.pixel(x, 20, BG);
        }
        for y in 98..102 {
            s.pixel(87, y, BG);
        }
        for y in 52..92 {
            s.pixel(55, y, INK);
        }
        for y in 52..71 {
            s.pixel(24, y, INK);
        }
        assert_eq!(s.run(), [a, b]);
    }

    #[test]
    fn shared_grid_borders_are_not_nodes_even_without_a_ruled_region() {
        for columns in [1, 2] {
            let mut s = Sheet::new();
            for y in [22, 56, 90] {
                for col in 0..columns {
                    s.rect([22 + col * 50, y, 51, 35], INK);
                }
            }
            assert!(s.run().is_empty());
        }
    }

    #[test]
    fn lone_outline_and_existing_filled_node_do_not_make_a_repeat() {
        let mut s = Sheet::new();
        let occupied = [24, 20, 64, 32];
        s.rect(occupied, INK);
        s.rect([24, 92, 64, 32], INK);
        s.report.push("shape", occupied);
        assert_eq!(s.run(), [occupied]);
    }

    #[test]
    fn dense_pattern_suppresses_superimposed_boxes() {
        let mut s = Sheet::new();
        for y in 0..150 {
            for x in 0..200 {
                if (x + y) % 2 == 0 {
                    s.pixel(x, y, INK);
                }
            }
        }
        s.rect([24, 20, 64, 32], INK);
        s.rect([24, 92, 64, 32], INK);
        assert!(s.run().is_empty());
    }
}
