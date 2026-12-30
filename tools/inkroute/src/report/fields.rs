//! Suggest stacked form fields from repeated geometry, not recognition text.

use crate::{layout::Rect, paragraphs::DraftLine};
use serde::Serialize;

#[derive(Debug, Serialize)]
pub(super) struct FieldPair {
    id: String,
    label_line_id: String,
    value_line_id: String,
    column: u32,
    pixel_bounds: Rect,
    reason: &'static str,
}

#[derive(Clone, Copy)]
struct Stack {
    label: Rect,
    value: Rect,
    column: u32,
    gap: i32,
}

// The caller supplies validated bounded rectangles. Signed differences and
// threshold products fit in i32, including for overlapping rectangles.
fn gap(upper: Rect, lower: Rect) -> i32 {
    lower[1] as i32 - (upper[1] + upper[3]) as i32
}

fn overlap(a: Rect, b: Rect) -> i32 {
    (a[0] + a[2]).min(b[0] + b[2]) as i32 - a[0].max(b[0]) as i32
}

fn aligned(a: Rect, b: Rect) -> bool {
    2 * a[0].abs_diff(b[0]) <= a[3].min(b[3])
}

impl Stack {
    fn candidate(label: &DraftLine, value: &DraftLine) -> Option<Self> {
        if label.column != value.column || label.cell.is_some() || value.cell.is_some() {
            return None;
        }
        let a = label.pixel_bounds;
        let b = value.pixel_bounds;
        let h = a[3].min(b[3]) as i32;
        let scale = a[3].max(b[3]) as i32;
        let indent = b[0] as i32 - a[0] as i32;
        let gap = gap(a, b);
        // Compact lead lines, a visible but modest indent, and a shared span.
        (a[2] <= 12 * a[3]
            // A value with ascenders and descenders may be taller than its label.
            && 2 * scale <= 5 * h
            && 2 * indent >= h
            && indent <= 3 * h
            && 4 * overlap(a, b) >= a[2].min(b[2]) as i32
            && (0..=2 * scale).contains(&gap))
        .then_some(Self {
            label: a,
            value: b,
            column: label.column,
            gap,
        })
    }

    fn scale(self) -> i32 {
        self.label[3].max(self.value[3]) as i32
    }

    fn similar(self, next: Self) -> bool {
        let same_role =
            |a: Rect, b: Rect| aligned(a, b) && 2 * a[3].max(b[3]) <= 3 * a[3].min(b[3]);
        self.column == next.column
            && same_role(self.label, next.label)
            && same_role(self.value, next.value)
            && 2 * (self.gap - next.gap).abs() <= self.scale().min(next.scale())
    }

    fn repeats(self, next: Self) -> bool {
        let between = gap(self.value, next.label);
        let scale = self.scale().max(next.scale());
        self.similar(next)
            && overlap(self.value, next.label) > 0
            && 2 * (between - self.gap.max(next.gap)) >= scale
            && between <= 4 * scale
    }

    fn touches(self, line: &DraftLine, before: bool) -> bool {
        if line.column != self.column || line.cell.is_some() {
            return false;
        }
        let rect = line.pixel_bounds;
        let distance = if before {
            gap(rect, self.label)
        } else {
            gap(self.value, rect)
        };
        // An overlapping neighbor, or a close continuation at either margin,
        // makes the outer boundary of the run uncertain.
        distance < 0
            || (2 * distance <= 2 * self.gap + self.scale()
                && [self.label, self.value]
                    .into_iter()
                    .any(|role| aligned(role, rect) && overlap(role, rect) > 0))
    }

    fn field(self, first: usize, ordinal: usize) -> FieldPair {
        let [x, y, w, _] = self.label;
        let [vx, vy, vw, vh] = self.value;
        FieldPair {
            id: format!("field-{ordinal}"),
            label_line_id: format!("line-{}", first + 1),
            value_line_id: format!("line-{}", first + 2),
            column: self.column,
            pixel_bounds: [x, y, w.max(vx + vw - x), vy + vh - y],
            reason: "repeated_indent",
        }
    }
}

/// Return suggestions in canonical draft order. The caller skips grid pages.
pub(super) fn pairs(lines: &[DraftLine]) -> Vec<FieldPair> {
    let edges: Vec<_> = lines
        .windows(2)
        .map(|w| Stack::candidate(&w[0], &w[1]))
        .collect();
    let candidates: Vec<_> = edges
        .iter()
        .enumerate()
        .filter_map(|(i, edge)| edge.map(|stack| (i, stack)))
        .collect();
    let mut fields = Vec::new();
    // A run must consume consecutive pairs of lines, without skipping a line
    // or a competing edge. Reject ambiguous boundaries and cumulative drift.
    for run in candidates.chunk_by(|&(i, a), &(j, b)| j == i + 2 && a.repeats(b)) {
        let &[(start, first), .., (end, last)] = run else {
            continue;
        };
        if !run.iter().all(|(_, stack)| first.similar(*stack))
            || (start > 0 && (edges[start - 1].is_some() || first.touches(&lines[start - 1], true)))
            || lines
                .get(end + 2)
                .is_some_and(|line| edges[end + 1].is_some() || last.touches(line, false))
        {
            continue;
        }
        for &(i, stack) in run {
            fields.push(stack.field(i, fields.len() + 1));
        }
    }
    fields
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, to_value};

    fn line(pixel_bounds: Rect) -> DraftLine {
        DraftLine {
            pixel_bounds,
            column: 1,
            cell: None,
            text: None,
        }
    }

    fn form() -> [DraftLine; 4] {
        [
            line([86, 276, 218, 28]),
            line([115, 361, 390, 49]),
            line([86, 505, 200, 28]),
            line([115, 590, 332, 46]),
        ]
    }

    #[test]
    fn reports_only_geometry_and_canonical_references() {
        let mut body = form();
        body[0].text = Some("unused synthetic text".into());
        let mut lines = vec![line([86, 103, 540, 44])];
        lines.extend(body);
        lines.push(line([86, 834, 360, 25]));
        assert_eq!(
            to_value(pairs(&lines)).unwrap(),
            json!([
                {"id": "field-1", "label_line_id": "line-2", "value_line_id": "line-3",
                 "column": 1, "pixel_bounds": [86, 276, 419, 134], "reason": "repeated_indent"},
                {"id": "field-2", "label_line_id": "line-4", "value_line_id": "line-5",
                 "column": 1, "pixel_bounds": [86, 505, 361, 131], "reason": "repeated_indent"}
            ])
        );
    }

    #[test]
    fn needs_repetition_within_each_column() {
        let mut right = form();
        for line in &mut right {
            line.column = 2;
            line.pixel_bounds[0] += 500;
        }
        assert!(pairs(&form()[..2]).is_empty());
        let mut mixed = form();
        mixed[2].column = 2;
        mixed[3].column = 2;
        assert!(pairs(&mixed).is_empty());
        let lines: Vec<_> = form().into_iter().chain(right).collect();
        let fields = pairs(&lines);
        assert_eq!(fields.len(), 4);
        assert_eq!(fields[2].column, 2);
        assert_eq!(fields[2].label_line_id, "line-5");
    }

    #[test]
    fn rejects_cells_bad_spacing_and_nonoverlapping_spans() {
        for (i, bounds) in [
            (1, [115, 300, 390, 49]), // vertical overlap
            (1, [115, 420, 390, 49]), // distant value
            (0, [86, 276, 29, 28]),   // no shared horizontal span
            (3, [148, 590, 332, 46]), // value margins disagree
        ] {
            let mut lines = form();
            lines[i].pixel_bounds = bounds;
            assert!(pairs(&lines).is_empty(), "{bounds:?}");
        }
        for y in [467, 705] {
            let mut lines = form();
            lines[2].pixel_bounds[1] = y;
            lines[3].pixel_bounds[1] = y + 85;
            assert!(pairs(&lines).is_empty(), "second pair at {y}");
        }
        let mut lines = form();
        for line in &mut lines {
            line.cell = Some([1, 1]);
        }
        assert!(pairs(&lines).is_empty());
    }

    #[test]
    fn rejects_prose_and_competing_edges() {
        let hanging_prose = form().map(|mut line| {
            line.pixel_bounds[2] = 450;
            line
        });
        assert!(pairs(&hanging_prose).is_empty());
        for x in [115, 145] {
            let mut lines = Vec::from(form());
            lines.push(line([x, 680, 200, 32]));
            assert!(pairs(&lines).is_empty(), "neighbor at {x}");
        }
    }
}
