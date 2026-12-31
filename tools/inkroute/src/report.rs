//! Assemble review-only wire reports from a private preparation and its execution.
mod fields;
mod lines;
mod side;

use crate::authorization::{DraftOptions, Reading, Report};
use crate::deskew::{source_bounds, Deskewed};
use crate::draft::PreparedDraft;
use crate::execution::Abort;
use crate::paragraphs::group_lines;
use crate::{Crop, Failure};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fmt::Write;

const REPORT_LIMIT: usize = 16 * 1024 * 1024;

#[cfg(feature = "draft-cli")]
pub(crate) fn print_context(
    lines: &[crate::paragraphs::DraftLine],
    gutter: Option<[u32; 2]>,
) -> Value {
    let rects: Vec<_> = lines.iter().map(|line| line.pixel_bounds).collect();
    let links = gutter
        .and_then(|g| side::link(&rects, g, true))
        .unwrap_or_default();
    json!({
        "paragraphs":group_lines(lines, None).ok(),
        "stacked_candidates":fields::pairs(lines),
        "side_candidates":links.pairs,
        "unpaired_label_line_id":links.unpaired_label_line_id,
    })
}

pub(crate) fn hex(bytes: &[u8; 32]) -> String {
    let mut digest = String::with_capacity(64);
    for b in bytes {
        write!(digest, "{b:02x}").expect("writing to a String cannot fail");
    }
    digest
}

pub(crate) fn assemble(
    source: &Crop<'_>,
    analysis: &Crop<'_>,
    corrected: Option<&Deskewed<'_>>,
    options: &DraftOptions,
    draft: &PreparedDraft,
    result: Option<&Report<Result<Reading, Failure>>>,
    evidence: bool,
) -> Result<Vec<u8>, Abort> {
    let layout = &draft.layout;
    let hash: [u8; 32] = Sha256::digest(analysis.pixels).into();
    let (lines, grouping) = match (draft.reason, result) {
        (Some(_), None) => (Vec::new(), Vec::new()),
        (None, Some(report))
            if report.page_sha256 == hash && report.execution.plan().page == options.page =>
        {
            lines::lines(draft, report, options, evidence)?
        }
        _ => return Err(Abort::InvalidReport),
    };
    let mut inner = json!({
        "draft_version": 1, "review_required": true, "baseline": draft.baseline,
        "page": options.page, "width": analysis.width, "height": analysis.height,
        "page_sha256": hex(&hash), "layout_status": layout.status,
        "detected": layout.lines, "faint": layout.faint, "uncovered": layout.uncovered,
        "gutter": layout.gutter, "grid": layout.grid, "reason": draft.reason,
    });
    inner["lines"] = Value::Array(lines);
    if evidence {
        inner["revcity_evidence_version"] = json!(1);
    }
    if options.field_pairs {
        // Never infer a form across table rows, cells or an empty grid.
        let pairs = if layout.grid.is_none() {
            fields::pairs(&grouping)
        } else {
            Vec::new()
        };
        inner["field_pairs_version"] = json!(1);
        inner["field_pairs"] = serde_json::to_value(pairs).map_err(|_| Abort::InvalidReport)?;
    }
    if options.side_fields {
        // Blocked layouts may retain detections, but have no line IDs to link.
        let partial = options.allow_missing_value;
        let links = layout
            .gutter
            .filter(|_| layout.grid.is_none() && draft.reason.is_none())
            .and_then(|gutter| side::link(&layout.lines, gutter, partial))
            .unwrap_or_default();
        if partial {
            inner["unpaired_label_line_id"] = json!(links.unpaired_label_line_id);
        }
        inner["side_fields_version"] = json!(if partial { 2 } else { 1 });
        inner["side_fields"] =
            serde_json::to_value(links.pairs).map_err(|_| Abort::InvalidReport)?;
    }
    if options.paragraphs {
        let grid_top = layout
            .grid
            .as_ref()
            .and_then(|grid| grid.horizontal.first())
            .map(|rule| rule[0]);
        let groups = group_lines(&grouping, grid_top).map_err(|_| Abort::InvalidReport)?;
        inner["paragraphs_version"] = json!(1);
        inner["paragraphs"] = serde_json::to_value(groups).map_err(|_| Abort::InvalidReport)?;
    }
    // Deskew wraps the complete analysis report, including blocked detections.
    let report = if let Some(transform) = corrected {
        let boxes = layout
            .lines
            .iter()
            .map(|&bounds| {
                source_bounds(bounds, source.width, source.height, transform.slope)
                    .ok_or(Abort::InvalidReport)
            })
            .collect::<Result<Vec<_>, _>>()?;
        let mut outer = json!({
            "draft_version": 2, "baseline": "deskew-v1", "review_required": true,
            "page": options.page, "width": source.width, "height": source.height,
            "page_sha256": hex(&Sha256::digest(source.pixels).into()),
            "transform": {"slope_per_mille": transform.slope, "reason": transform.reason},
            "source_detected": boxes,
        });
        outer["draft"] = inner;
        outer
    } else {
        inner
    };
    let mut bytes = serde_json::to_vec(&report).map_err(|_| Abort::InvalidReport)?;
    if bytes.len() >= REPORT_LIMIT {
        return Err(Abort::InvalidReport);
    }
    bytes.push(b'\n');
    Ok(bytes)
}
