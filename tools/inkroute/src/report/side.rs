//! Tentative across-gutter links. Never split a line or change reading order.

use crate::layout::Rect;
use serde::Serialize;

#[derive(Debug, Serialize)]
pub(super) struct SideField {
    id: String,
    label_line_id: String,
    value_line_id: String,
    pixel_bounds: Rect,
    reason: &'static str,
}

fn aligned(column: &[Rect], scale: u32) -> bool {
    let (mut min, mut max) = (column[0][0], column[0][0]);
    for &[x, ..] in column {
        min = min.min(x);
        max = max.max(x);
    }
    2 * (max - min) <= scale
}

#[derive(Default)]
pub(super) struct Links {
    pub pairs: Vec<SideField>,
    pub unpaired_label_line_id: Option<String>,
}

fn overlap(a: Rect, b: Rect) -> u32 {
    (a[1] + a[3])
        .min(b[1] + b[3])
        .saturating_sub(a[1].max(b[1]))
}

// A weak match is not a blank. Only skip a unique interior label with no
// vertical intersection at all, not even with a faint value in another row.
fn interior_gap(labels: &[Rect], values: &[Rect]) -> Option<usize> {
    let mut gaps = labels
        .iter()
        .enumerate()
        .filter(|&(_, &label)| values.iter().all(|&value| overlap(label, value) == 0));
    let (i, _) = gaps.next()?;
    (i > 0 && i + 1 < labels.len() && gaps.next().is_none()).then_some(i)
}

/// The report builder has checked the bounded boxes against the executed
/// plan. Column order is canonical; never sort, rematch, or invent a line.
pub(super) fn link(lines: &[Rect], [left, right]: [u32; 2], partial: bool) -> Option<Links> {
    let split = lines.partition_point(|r| r[0] + r[2] <= left);
    let (labels, values) = lines.split_at(split);
    if values.len() < 3 || values.iter().any(|r| r[0] < right) {
        return None;
    }
    let gap = match labels.len().checked_sub(values.len())? {
        0 => None,
        1 if partial => Some(interior_gap(labels, values)?),
        _ => return None,
    };
    let mut heights: Vec<_> = lines.iter().map(|r| r[3]).collect();
    heights.sort_unstable();
    let scale = (heights[(lines.len() - 1) / 2] + heights[lines.len() / 2]) / 2;
    if !aligned(labels, scale) || !aligned(values, scale) {
        return None;
    }

    let mut pairs = Vec::with_capacity(values.len());
    let mut previous_bottom = None;
    let mut longer = 0;
    for (i, &label @ [x, y, w, h]) in labels.iter().enumerate() {
        if x + w > left || w > 9 * h {
            return None;
        }
        let (top, end) = if Some(i) == gap {
            if 2 * h < scale || h > 2 * scale {
                return None;
            }
            (y, y + h)
        } else {
            let j = pairs.len();
            let value @ [vx, vy, vw, vh] = values[j];
            if 2 * overlap(label, value) < h.min(vh) || h.max(vh) > 2 * h.min(vh) {
                return None;
            }
            let top = y.min(vy);
            let end = (y + h).max(vy + vh);
            longer += usize::from(2 * vw >= 3 * w);
            pairs.push(SideField {
                id: format!("side-{}", j + 1),
                label_line_id: format!("line-{}", i + 1),
                value_line_id: format!("line-{}", split + j + 1),
                pixel_bounds: [x, top, vx + vw - x, end - top],
                reason: "aligned_columns",
            });
            (top, end)
        };
        // Include the unpaired label in spacing checks on both sides of it.
        if let Some(prev) = previous_bottom {
            if !(scale..=10 * scale).contains(&top.saturating_sub(prev)) {
                return None;
            }
        }
        previous_bottom = Some(end);
    }
    // An unmatched label supplies no evidence of width contrast.
    (3 * longer >= 2 * values.len()).then(|| Links {
        pairs,
        unpaired_label_line_id: gap.map(|i| format!("line-{}", i + 1)),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const GUTTER: [u32; 2] = [90, 150];
    const FORM: [Rect; 6] = [
        [10, 20, 60, 10],
        [12, 70, 65, 10],
        [11, 120, 60, 10],
        [150, 15, 110, 10],
        [151, 73, 115, 10],
        [150, 120, 70, 10],
    ];

    fn pairs(lines: &[Rect], gutter: [u32; 2]) -> Vec<SideField> {
        link(lines, gutter, false).unwrap_or_default().pairs
    }

    #[test]
    fn every_interior_gap_preserves_the_original_indices() {
        for n in 4..=16 {
            let labels: Vec<_> = (0..n).map(|i| [10, 20 + i * 70, 60, 10]).collect();
            for missing in 0..n {
                let mut page = labels.clone();
                page.extend(
                    (0..n)
                        .filter(|&i| i != missing)
                        .map(|i| [150, 21 + i * 70, 110, 10]),
                );
                assert!(link(&page, GUTTER, false).is_none());
                let links = link(&page, GUTTER, true);
                if missing == 0 || missing == n - 1 {
                    assert!(links.is_none());
                    continue;
                }
                let links = links.unwrap();
                assert_eq!(
                    links.unpaired_label_line_id,
                    Some(format!("line-{}", missing + 1))
                );
                assert_eq!(links.pairs.len(), (n - 1) as usize);
                for (j, pair) in (0..n).filter(|&i| i != missing).zip(links.pairs) {
                    let rank = j + 1 - u32::from(j > missing);
                    assert_eq!(pair.id, format!("side-{rank}"));
                    assert_eq!(pair.label_line_id, format!("line-{}", j + 1));
                    assert_eq!(pair.value_line_id, format!("line-{}", n + rank));
                }
            }
        }
    }

    #[test]
    fn partial_is_not_permission_to_drop_a_weak_or_badly_spaced_row() {
        let mut page = FORM.to_vec();
        page.insert(1, [10, 45, 60, 10]);
        assert!(link(&page, GUTTER, true).is_some());
        for (i, rect) in [
            (1, [10, 24, 60, 10]),   // one pixel of overlap with first value
            (1, [10, 58, 60, 10]),   // crowds next row
            (1, [10, 45, 60, 3]),    // tiny fragment
            (1, [21, 45, 60, 10]),   // shifted left margin
            (5, [151, 76, 115, 10]), // another value overlaps by less than half
            (5, [151, 85, 115, 10]), // second gap
        ] {
            let mut bad = page.clone();
            bad[i] = rect;
            assert!(link(&bad, GUTTER, true).is_none(), "{rect:?}");
        }
    }

    #[test]
    fn keeps_column_major_ids_and_both_vertical_extremes() {
        let links = pairs(&FORM, GUTTER);
        assert_eq!(links.len(), 3);
        assert_eq!(links[0].pixel_bounds, [10, 15, 250, 15]);
        assert_eq!(links[1].pixel_bounds, [12, 70, 254, 13]);
        assert_eq!(links[2].label_line_id, "line-3");
        assert_eq!(links[2].value_line_id, "line-6");
    }

    #[test]
    fn one_bad_row_withholds_the_entire_set() {
        for (i, rect) in [
            (3, [150, 14, 110, 10]), // less than half overlap
            (2, [16, 120, 60, 10]),  // drift from first margin
            (4, [149, 73, 115, 10]), // crosses gutter
            (4, [151, 73, 72, 10]),  // only one long value remains
            (5, [150, 120, 70, 21]), // incompatible heights
            (2, [11, 120, 80, 10]),  // label over gutter
        ] {
            let mut lines = FORM;
            lines[i] = rect;
            assert!(pairs(&lines, GUTTER).is_empty(), "{rect:?}");
        }
        assert!(pairs(&FORM[..5], GUTTER).is_empty());
        assert!(pairs(&[FORM[0], FORM[1], FORM[3], FORM[4]], GUTTER).is_empty());
    }

    #[test]
    fn spacing_uses_whole_rows_and_preserves_scale() {
        for y in [70, 89, 184] {
            let mut lines = FORM;
            lines[2][1] = y;
            lines[5][1] = y;
            assert!(pairs(&lines, GUTTER).is_empty());
        }
        let doubled = FORM.map(|r| r.map(|v| 2 * v));
        assert_eq!(pairs(&doubled, GUTTER.map(|v| 2 * v)).len(), 3);
    }
}
