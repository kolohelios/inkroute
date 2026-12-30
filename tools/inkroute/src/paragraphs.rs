//! Group draft lines by geometry without consulting recognition outcomes.

use crate::layout::Rect;
use serde::{Deserialize, Serialize};

/// A line in draft order. The host supplies `text` only for resolved lines.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DraftLine {
    pub pixel_bounds: Rect,
    pub column: u32,
    /// One-based `[row, column]`, if this line is in a table cell.
    pub cell: Option<[u32; 2]>,
    pub text: Option<String>,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct Paragraph {
    pub id: String,
    pub line_ids: Vec<String>,
    pub pixel_bounds: Rect,
    pub column: u32,
    pub cell: Option<[u32; 2]>,
    pub start_reason: Boundary,
    pub text: Option<String>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Boundary {
    PageStart,
    ColumnChange,
    CellChange,
    GridBreak,
    YOverlap,
    SizeJump,
    HorizontalSeparation,
    VerticalGap,
    FirstLineIndent,
    LeftShift,
    ShortLead,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Invalid;

const MAX_LINES: usize = 32;
const MAX_EDGE: u32 = 10_000;
const MAX_TEXT_BYTES: usize = 65_536;

fn valid_line(line: &DraftLine) -> bool {
    let [x, y, w, h] = line.pixel_bounds;
    let valid_axis = |start: u32, length: u32| {
        length > 0 && start.checked_add(length).is_some_and(|end| end <= MAX_EDGE)
    };
    valid_axis(x, w)
        && valid_axis(y, h)
        && matches!(line.column, 1 | 2)
        && line
            .cell
            .is_none_or(|[row, col]| (1..=512).contains(&row) && (1..=16).contains(&col))
        && line.text.as_ref().is_none_or(|s| s.len() <= MAX_TEXT_BYTES)
}

/// Group contiguous lines in caller order. IDs are one-based within the draft.
/// Pass the first horizontal rule's y coordinate even if every cell is empty.
/// Returns `Invalid` for more than 32 lines or out-of-range geometry or text.
pub fn group_lines(lines: &[DraftLine], grid_top: Option<u32>) -> Result<Vec<Paragraph>, Invalid> {
    if grid_top.is_some_and(|y| y >= MAX_EDGE)
        || lines.len() > MAX_LINES
        || !lines.iter().all(valid_line)
    {
        return Err(Invalid);
    }
    let mut paragraphs = Vec::new();
    if lines.is_empty() {
        return Ok(paragraphs);
    }

    let mut start = 0;
    let mut reason = Boundary::PageStart;
    for (i, pair) in lines.windows(2).enumerate() {
        if let Some(boundary) = hard_boundary(&pair[0], &pair[1], grid_top) {
            let end = i + 1;
            group_run(&lines[start..end], start, reason, &mut paragraphs);
            start = end;
            reason = boundary;
        }
    }
    group_run(&lines[start..], start, reason, &mut paragraphs);
    Ok(paragraphs)
}

// The geometry helpers below only receive validated rectangles. All edge sums,
// signed differences, and scaled threshold products fit comfortably in i32.
fn gap(previous: Rect, current: Rect) -> i32 {
    current[1] as i32 - (previous[1] + previous[3]) as i32
}

fn hard_boundary(
    previous: &DraftLine,
    current: &DraftLine,
    grid_top: Option<u32>,
) -> Option<Boundary> {
    let a = previous.pixel_bounds;
    let b = current.pixel_bounds;
    if previous.column != current.column {
        Some(Boundary::ColumnChange)
    } else if previous.cell != current.cell {
        Some(Boundary::CellChange)
    } else if grid_top.is_some_and(|top| a[1] < top && b[1] >= top) {
        Some(Boundary::GridBreak)
    } else if gap(a, b) < 0 {
        Some(Boundary::YOverlap)
    } else if 2 * a[3].max(b[3]) >= 3 * a[3].min(b[3]) {
        Some(Boundary::SizeJump)
    } else {
        let overlap = (a[0] + a[2]).min(b[0] + b[2]) as i32 - a[0].max(b[0]) as i32;
        (2 * overlap < a[2].min(b[2]) as i32).then_some(Boundary::HorizontalSeparation)
    }
}

// Eighth-pixel units keep both half-integer medians and quarter-height
// thresholds exact. Each run is nonempty and has no hard internal boundaries.
const SCALE: i32 = 8;

fn group_run(
    run: &[DraftLine],
    offset: usize,
    mut reason: Boundary,
    paragraphs: &mut Vec<Paragraph>,
) {
    let mut heights: Vec<_> = run.iter().map(|line| line.pixel_bounds[3] as i32).collect();
    heights.sort_unstable();
    let height = (heights[(heights.len() - 1) / 2] + heights[heights.len() / 2]) * (SCALE / 2);
    let gaps = run
        .windows(2)
        .map(|pair| SCALE * gap(pair[0].pixel_bounds, pair[1].pixel_bounds));
    let mut ordinary: Vec<_> = gaps.clone().filter(|&gap| gap <= 5 * height / 4).collect();
    ordinary.sort_unstable();
    // Lower-quartile spacing limits the effect of recurring paragraph breaks.
    // A single gap cannot set its own limit.
    let spacing = if ordinary.len() >= 2 {
        ordinary[(ordinary.len() - 1) / 4]
    } else {
        height / 4
    };
    let gap_limit = (spacing + height / 2).clamp(3 * height / 4, 3 * height / 2);

    let mut start = 0;
    let mut margin = run[0].pixel_bounds[0];
    for ((i, line), gap) in run.iter().enumerate().skip(1).zip(gaps) {
        let [x, _, width, _] = line.pixel_bounds;
        let shift = SCALE * (x as i32 - margin as i32);
        let single = i == start + 1;
        let indent = 3 * height / 4;
        let boundary = if gap > gap_limit {
            Some(Boundary::VerticalGap)
        } else if shift >= indent {
            Some(Boundary::FirstLineIndent)
        } else if shift <= -indent && (!single || -shift > 3 * height) {
            Some(Boundary::LeftShift)
        } else if single
            && run[start].cell.is_none()
            && shift.abs() < indent
            && SCALE * width as i32 >= 6 * height
            && 3 * run[start].pixel_bounds[2] <= width
        {
            // A very short flush lead above a full line may be a heading.
            Some(Boundary::ShortLead)
        } else {
            None
        };
        if let Some(boundary) = boundary {
            push_paragraph(paragraphs, &run[start..i], offset + start, reason);
            start = i;
            reason = boundary;
            margin = x;
        } else if single {
            // An indented first line belongs with the flush body that follows.
            margin = margin.min(x);
        }
    }
    push_paragraph(paragraphs, &run[start..], offset + start, reason);
}

fn push_paragraph(
    paragraphs: &mut Vec<Paragraph>,
    lines: &[DraftLine],
    offset: usize,
    start_reason: Boundary,
) {
    let first = &lines[0];
    let [mut left, mut top, w, h] = first.pixel_bounds;
    let (mut right, mut bottom) = (left + w, top + h);
    for line in &lines[1..] {
        let [x, y, w, h] = line.pixel_bounds;
        left = left.min(x);
        top = top.min(y);
        right = right.max(x + w);
        bottom = bottom.max(y + h);
    }
    let texts: Option<Vec<_>> = lines
        .iter()
        .map(|line| line.text.as_deref().filter(|s| !s.trim().is_empty()))
        .collect();
    paragraphs.push(Paragraph {
        id: format!("paragraph-{}", paragraphs.len() + 1),
        line_ids: (offset + 1..=offset + lines.len())
            .map(|i| format!("line-{i}"))
            .collect(),
        pixel_bounds: [left, top, right - left, bottom - top],
        column: first.column,
        cell: first.cell,
        start_reason,
        text: texts.map(|parts| parts.join(" ")),
    });
}
