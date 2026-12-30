use inkroute::paragraphs::{self, DraftLine, Invalid, Paragraph};
use serde_json::{json, to_value};

fn group_lines(lines: &[DraftLine]) -> Result<Vec<Paragraph>, Invalid> {
    paragraphs::group_lines(lines, None)
}

#[test]
fn empty_table_separates_otherwise_close_lines() {
    let lines = [line(10, 0), line(10, 21)];
    assert_eq!(group_lines(&lines).unwrap().len(), 1);
    let split = paragraphs::group_lines(&lines, Some(13)).unwrap();
    assert_eq!(split[1].start_reason, paragraphs::Boundary::GridBreak);
}

fn line(x: u32, y: u32) -> DraftLine {
    DraftLine {
        pixel_bounds: [x, y, 100, 12],
        column: 1,
        cell: None,
        text: Some("word".into()),
    }
}

fn width(x: u32, y: u32, w: u32) -> DraftLine {
    DraftLine {
        pixel_bounds: [x, y, w, 12],
        ..line(x, y)
    }
}

fn in_cell(line: DraftLine, cell: [u32; 2]) -> DraftLine {
    DraftLine {
        cell: Some(cell),
        ..line
    }
}

fn assert_groups(lines: &[DraftLine], expected: &[(&str, &[u32])]) {
    let paragraphs = group_lines(lines).unwrap();
    assert_eq!(paragraphs.len(), expected.len(), "{paragraphs:?}");
    for (paragraph, &(reason, ids)) in paragraphs.iter().zip(expected) {
        assert_eq!(to_value(paragraph.start_reason).unwrap(), json!(reason));
        let ids: Vec<_> = ids.iter().map(|id| format!("line-{id}")).collect();
        assert_eq!(paragraph.line_ids, ids);
    }
}

#[test]
fn empty_and_exact_result() {
    assert!(group_lines(&[]).unwrap().is_empty());
    let lines = [
        DraftLine {
            text: Some("  café-".into()),
            ..line(12, 5)
        },
        DraftLine {
            pixel_bounds: [10, 20, 88, 11],
            text: Some("n\u{0303}ext\t ".into()),
            ..line(10, 20)
        },
    ];
    assert_eq!(
        to_value(group_lines(&lines).unwrap()).unwrap(),
        json!([{
            "id": "paragraph-1",
            "line_ids": ["line-1", "line-2"],
            "pixel_bounds": [10, 5, 102, 26],
            "column": 1,
            "cell": null,
            "start_reason": "page_start",
            "text": "  café- n\u{0303}ext\t ",
        }]),
    );
}

#[test]
fn gap_threshold_and_scaling() {
    // With ordinary gaps of 3px, 9px stays together and 10px breaks.
    for scale in [1, 2, 5] {
        let lines = [0, 15, 36, 51, 73, 88].map(|y| DraftLine {
            pixel_bounds: [10, y, 100, 12].map(|v| v * scale),
            ..line(10, y)
        });
        assert_groups(
            &lines,
            &[("page_start", &[1, 2, 3, 4]), ("vertical_gap", &[5, 6])],
        );
    }
    // A 10px gap can be normal in a looser local cadence.
    assert_groups(
        &[0, 20, 40, 62].map(|y| line(10, y)),
        &[("page_start", &[1, 2, 3, 4])],
    );
    assert_groups(
        &[0, 15, 37, 59].map(|y| line(10, y)),
        &[
            ("page_start", &[1, 2]),
            ("vertical_gap", &[3]),
            ("vertical_gap", &[4]),
        ],
    );
}

#[test]
fn indent_starts_group_but_stays_with_flush_body() {
    let mut lines = [
        line(20, 0),
        width(19, 15, 68),
        width(29, 30, 87),
        line(20, 45),
        width(21, 60, 35),
    ];
    assert_groups(
        &lines,
        &[("page_start", &[1, 2]), ("first_line_indent", &[3, 4, 5])],
    );
    assert_groups(&lines[2..], &[("page_start", &[1, 2, 3])]);
    lines[2].pixel_bounds[0] = 27; // One pixel below the threshold.
    assert_groups(&lines, &[("page_start", &[1, 2, 3, 4, 5])]);
}

#[test]
fn columns_and_cells_preserve_input_order() {
    let columns = [
        line(12, 50),
        line(12, 65),
        DraftLine {
            column: 2,
            ..line(160, 5)
        },
    ];
    assert_groups(
        &columns,
        &[("page_start", &[1, 2]), ("column_change", &[3])],
    );
    assert_eq!(group_lines(&columns).unwrap()[1].column, 2);

    let cells = [
        line(10, 0),
        in_cell(width(10, 15, 23), [1, 1]),
        in_cell(width(10, 30, 75), [1, 1]),
        in_cell(line(100, 15), [1, 2]),
        in_cell(line(10, 50), [2, 1]),
        line(10, 65),
    ];
    assert_groups(
        &cells,
        &[
            ("page_start", &[1]),
            ("cell_change", &[2, 3]),
            ("cell_change", &[4]),
            ("cell_change", &[5]),
            ("cell_change", &[6]),
        ],
    );
    let paragraphs = group_lines(&cells).unwrap();
    for (i, (paragraph, cell)) in paragraphs
        .iter()
        .zip([None, Some([1, 1]), Some([1, 2]), Some([2, 1]), None])
        .enumerate()
    {
        assert_eq!(paragraph.id, format!("paragraph-{}", i + 1));
        assert_eq!(paragraph.cell, cell);
    }
}

#[test]
fn conservative_geometry() {
    for (reason, first, second) in [
        ("y_overlap", line(10, 0), line(130, 0)),
        (
            "size_jump",
            DraftLine {
                pixel_bounds: [10, 0, 100, 18],
                ..line(10, 0)
            },
            line(10, 20),
        ),
        ("horizontal_separation", line(10, 0), line(110, 15)),
        ("left_shift", width(49, 0, 30), line(10, 15)),
        ("short_lead", width(10, 0, 30), line(10, 15)),
    ] {
        assert_groups(&[first, second], &[("page_start", &[1]), (reason, &[2])]);
    }
    // Touching vertical edges and a ragged right edge are not breaks.
    assert_groups(
        &[line(10, 0), width(10, 12, 23), line(10, 26)],
        &[("page_start", &[1, 2, 3])],
    );
}

#[test]
fn unresolved_or_blank_text_does_not_change_geometry() {
    let mut lines = [line(10, 0), line(10, 15)];
    let mut expected = group_lines(&lines).unwrap();
    assert_eq!(expected[0].text.as_deref(), Some("word word"));
    expected[0].text = None;
    // The host maps comparison and manual lines to None.
    for text in [None, Some("\t\n\u{00a0}"), Some("")] {
        lines[1].text = text.map(str::to_owned);
        assert_eq!(group_lines(&lines).unwrap(), expected, "{text:?}");
    }
}

#[test]
fn grouping_is_repeatable_and_outputs_are_independent() {
    let lines = [in_cell(line(10, 0), [1, 1]), in_cell(line(10, 15), [1, 1])];
    let mut first = group_lines(&lines).unwrap();
    let again = group_lines(&lines).unwrap();
    assert_eq!(first, again);
    first[0].pixel_bounds[0] = 0;
    first[0].cell = Some([2, 2]);
    first[0].line_ids.pop();
    assert_ne!(first, again);
    for (line, y) in lines.iter().zip([0, 15]) {
        assert_eq!(line.pixel_bounds, [10, y, 100, 12]);
        assert_eq!(line.column, 1);
        assert_eq!(line.cell, Some([1, 1]));
        assert_eq!(line.text.as_deref(), Some("word"));
    }
    assert_eq!(again, group_lines(&lines).unwrap());
}

#[test]
fn rejects_invalid_columns_cells_and_bounds() {
    for column in [0, 3] {
        let invalid = DraftLine {
            column,
            ..line(10, 15)
        };
        assert!(
            group_lines(&[line(10, 0), invalid]).is_err(),
            "column {column}"
        );
    }
    for cell in [[0, 1], [1, 0]] {
        assert!(
            group_lines(&[in_cell(line(10, 0), cell)]).is_err(),
            "cell {cell:?}"
        );
    }
    for bounds in [
        [0, 0, 0, 12],
        [0, 0, 100, 0],
        [9_901, 0, 100, 12],
        [0, 9_989, 100, 12],
        [u32::MAX, 0, 100, 12],
        [0, u32::MAX, 100, 12],
    ] {
        let invalid = DraftLine {
            pixel_bounds: bounds,
            ..line(0, 0)
        };
        assert!(group_lines(&[invalid]).is_err(), "bounds {bounds:?}");
    }
    assert!(group_lines(&[line(9_900, 9_988)]).is_ok());
}

#[test]
fn enforces_line_count_and_text_byte_limits() {
    let mut lines: Vec<_> = (0..32).map(|i| line(10, 15 * i)).collect();
    assert!(group_lines(&lines).is_ok());
    lines.push(line(10, 15 * 32));
    assert!(group_lines(&lines).is_err());

    let mut lines = [DraftLine {
        text: Some("é".repeat(32_768)),
        ..line(10, 0)
    }];
    assert!(group_lines(&lines).is_ok());
    lines[0].text.as_mut().unwrap().push('x');
    assert!(group_lines(&lines).is_err());
}
