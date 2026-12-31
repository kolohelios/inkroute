use serde_json::{json, Value};

use crate::authorization::{Attempt, DraftOptions, Reading, Report};
use crate::draft::{Mode, PreparedDraft};
use crate::execution::{Abort, Outcome, PADDING};
use crate::paragraphs::DraftLine;
use crate::plan::{Action, Engine};
use crate::Failure;

fn interval(rules: &[[u32; 2]], start: u32, end: u32) -> Result<u32, Abort> {
    rules
        .windows(2)
        .position(|pair| pair[0][1] <= start && end <= pair[1][0])
        .map(|i| i as u32 + 1)
        .ok_or(Abort::InvalidPlan)
}

fn reply_status(reply: &Result<Reading, Failure>) -> Result<(&'static str, Option<&str>), Abort> {
    Ok(match reply {
        Ok(Reading {
            text: Some(text), ..
        }) if !text.is_empty() => ("text", Some(text)),
        Ok(Reading {
            text: None,
            alternatives: None,
        }) => ("no_text", None),
        Err(Failure::Unavailable) => ("unavailable", None),
        Err(Failure::Cancelled) => ("cancelled", None),
        Err(Failure::Timeout) => ("timeout", None),
        Err(Failure::Truncated) => ("truncated", None),
        Err(Failure::Malformed) => ("malformed", None),
        Err(Failure::Failed) => ("failed", None),
        Ok(_) | Err(Failure::InvalidCrop) => return Err(Abort::InvalidPlan),
    })
}

// The caller has already bound this execution to the draft's proposals and page.
pub(super) fn lines(
    draft: &PreparedDraft,
    report: &Report<Result<Reading, Failure>>,
    options: &DraftOptions,
    evidence: bool,
) -> Result<(Vec<Value>, Vec<DraftLine>), Abort> {
    let layout = &draft.layout;
    let execution = &report.execution;
    let steps = &execution.plan().steps;
    let metadata = execution.metadata();
    let outcomes = execution.outcomes();
    let count = layout.lines.len();
    let script = options.mode == Mode::Script;
    let compare = options.mode == Mode::Compare;
    let pin = options
        .revcity
        .as_ref()
        .map(|rev| rev.pin.to_ascii_lowercase());
    let label_count = if script { count } else { 0 };
    if draft.reason.is_some()
        || count == 0
        || [
            draft.regions.len(),
            steps.len(),
            metadata.len(),
            outcomes.len(),
        ]
        .into_iter()
        .any(|len| len != count)
        || draft.classifications.len() != label_count
    {
        return Err(Abort::InvalidPlan);
    }

    let mut lines = Vec::with_capacity(count);
    let mut grouping = Vec::new();
    for (i, &bounds) in layout.lines.iter().enumerate() {
        let [x, y, w, h] = bounds;
        let right = x.checked_add(w).ok_or(Abort::InvalidPlan)?;
        let bottom = y.checked_add(h).ok_or(Abort::InvalidPlan)?;
        let column = match layout.gutter {
            None => 1,
            Some([left, _]) if right <= left => 1,
            Some([_, right_start]) if x >= right_start => 2,
            Some(_) => return Err(Abort::InvalidPlan),
        };
        let mut cell = None;
        if let Some(grid) = &layout.grid {
            let top_rule = grid.horizontal.first().ok_or(Abort::InvalidPlan)?;
            let bottom_rule = grid.horizontal.last().ok_or(Abort::InvalidPlan)?;
            if bottom > top_rule[0] && y < bottom_rule[1] {
                cell = Some([
                    interval(&grid.horizontal, y, bottom)?,
                    interval(&grid.vertical, x, right)?,
                ]);
            }
        }
        let detection = if layout.faint.contains(&bounds) {
            "faint"
        } else {
            "primary"
        };

        let step = &steps[i];
        let engines = step.engines.as_slice();
        let rows = &outcomes[i];
        let mut status = match (&step.action, engines, compare) {
            (Action::Compare, [Engine::AppleVision, Engine::Revcity], true) => "comparison",
            (Action::Recognize, [_], false) | (Action::Manual | Action::Segment, [], false) => {
                "manual"
            }
            _ => return Err(Abort::InvalidPlan),
        };
        if rows.len() != engines.len() || metadata[i].is_none() != engines.is_empty() {
            return Err(Abort::InvalidPlan);
        }
        let mut text = None;
        let mut attempts = Vec::with_capacity(engines.len());
        for (&engine, outcome) in engines.iter().zip(rows) {
            let worker = report.launchers.get(&engine).ok_or(Abort::InvalidPlan)?;
            let revcity = engine == Engine::Revcity;
            let mut alternatives = None;
            let (attempt_status, attempt_text, runtime) = match (outcome, revcity, worker) {
                (
                    Outcome::AspectLimit | Outcome::Attempted(Attempt::Unavailable),
                    true,
                    Some(_),
                )
                | (Outcome::Attempted(Attempt::Unavailable), false, None) => {
                    ("unavailable", None, None)
                }
                (
                    Outcome::Attempted(Attempt::Dispatched {
                        reply,
                        runtime_sha256,
                    }),
                    _,
                    Some(_),
                ) => {
                    let runtime = runtime_sha256.as_deref();
                    if runtime.is_some() != revcity || (revcity && runtime != pin.as_deref()) {
                        return Err(Abort::InvalidPlan);
                    }
                    let (status, text) = reply_status(reply)?;
                    alternatives = reply.as_ref().ok().and_then(|r| r.alternatives.as_ref());
                    (status, text, runtime)
                }
                _ => return Err(Abort::InvalidPlan),
            };
            if !compare {
                status = attempt_status;
                text = attempt_text;
            }
            let mut attempt = json!({
                "engine": engine,
                "status": attempt_status,
                "text": attempt_text,
                "worker_sha256": worker.as_ref().map(super::hex),
                "runtime_sha256": runtime,
            });
            if evidence && revcity {
                let mut summary =
                    serde_json::to_value(alternatives).map_err(|_| Abort::InvalidReport)?;
                if summary.is_object() {
                    summary["calibrated"] = json!(false);
                }
                attempt["alternatives"] = summary;
            } else if alternatives.is_some() {
                return Err(Abort::InvalidReport);
            }
            attempts.push(attempt);
        }

        let mut line = serde_json::to_value(step).map_err(|_| Abort::InvalidPlan)?;
        let fields = line.as_object_mut().ok_or(Abort::InvalidPlan)?;
        fields.insert("id".into(), json!(step.region.id));
        fields.insert("origin".into(), json!(draft.regions[i].origin));
        fields.insert("pixel_bounds".into(), json!(bounds));
        fields.insert("column".into(), json!(column));
        fields.insert("cell".into(), json!(cell));
        fields.insert("detection".into(), json!(detection));
        fields.insert("policy".into(), json!(execution.plan().policy));
        fields.insert("status".into(), json!(status));
        fields.insert("text".into(), json!(text));
        fields.insert("attempts".into(), Value::Array(attempts));
        if let Some(hash) = &metadata[i] {
            fields.insert("padding".into(), json!(PADDING));
            fields.insert("crop_sha256".into(), json!(super::hex(hash)));
        }
        if script {
            let label =
                serde_json::to_value(draft.classifications[i]).map_err(|_| Abort::InvalidPlan)?;
            fields.insert("classification".into(), label);
        }
        if options.paragraphs || options.field_pairs {
            grouping.push(DraftLine {
                pixel_bounds: bounds,
                column,
                cell,
                text: text.filter(|_| options.paragraphs).map(str::to_owned),
            });
        }
        lines.push(line);
    }
    Ok((lines, grouping))
}
