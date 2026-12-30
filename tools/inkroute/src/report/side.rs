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

/// The report builder has checked the bounded analysis boxes against the
/// executed plan. They are in column order, including any faint detections.
/// A missing or displaced line must not shift every subsequent association.
pub(super) fn pairs(lines: &[Rect], [left, right]: [u32; 2]) -> Vec<SideField> {
    let rows = lines.len() / 2;
    if rows < 3 || lines.len() != 2 * rows {
        return Vec::new();
    }
    let (labels, values) = lines.split_at(rows);
    let mut heights: Vec<_> = lines.iter().map(|r| r[3]).collect();
    heights.sort_unstable();
    let scale = (heights[rows - 1] + heights[rows]) / 2;
    if !aligned(labels, scale) || !aligned(values, scale) {
        return Vec::new();
    }

    let mut bounds = Vec::with_capacity(rows);
    let mut previous_bottom = None;
    let mut longer = 0;
    for (&[x, y, w, h], &[vx, vy, vw, vh]) in labels.iter().zip(values) {
        let bottom = y + h;
        let value_bottom = vy + vh;
        let overlap = bottom.min(value_bottom).saturating_sub(y.max(vy));
        if x + w > left
            || vx < right
            || 2 * overlap < h.min(vh)
            || h.max(vh) > 2 * h.min(vh)
            || w > 9 * h
        {
            return Vec::new();
        }
        // Check spacing between whole rows, not just successive left lines.
        let top = y.min(vy);
        let end = bottom.max(value_bottom);
        if let Some(prev) = previous_bottom {
            if !(scale..=10 * scale).contains(&top.saturating_sub(prev)) {
                return Vec::new();
            }
        }
        previous_bottom = Some(end);
        longer += usize::from(2 * vw >= 3 * w);
        bounds.push([x, top, vx + vw - x, end - top]);
    }
    // Parallel prose columns often have similar lengths. Require a pronounced
    // width difference in at least two thirds of the rows, not just one outlier.
    if 3 * longer < 2 * rows {
        return Vec::new();
    }
    bounds
        .into_iter()
        .enumerate()
        .map(|(i, pixel_bounds)| SideField {
            id: format!("side-{}", i + 1),
            label_line_id: format!("line-{}", i + 1),
            value_line_id: format!("line-{}", i + rows + 1),
            pixel_bounds,
            reason: "aligned_columns",
        })
        .collect()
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
