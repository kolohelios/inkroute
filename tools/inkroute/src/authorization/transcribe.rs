//! One local page grant for independent transcription and structured evidence.
//! The host authorizes the entire page, including sensitive material, before use.
mod regions;
use super::{Attempt, PageGrant, Reading, RevCity, Revocation, Revoker};
use crate::draft::planner_bounds;
use crate::execution::{padded_size, Abort, Outcome, ATTEMPT_LIMIT, PADDING};
use crate::plan::{Engine, Kind, Region};
use crate::png::{decode_color_png, Page};
use crate::structure::Box4;
use crate::{Crop, Failure};
use serde::Serialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{collections::BTreeMap, path::PathBuf};

/// Paths are trusted installation settings, never page data.
pub struct LocalGrant<'a> {
    png: &'a [u8],
    recognizer: PathBuf,
    vision: PathBuf,
    revcity: Option<RevCity>,
    state: Revocation,
}

#[derive(Serialize)]
struct Item {
    id: usize,
    role: &'static str,
    source: usize,
    bounds: Box4,
    context_ids: Vec<usize>,
    status: &'static str,
    #[serde(skip)]
    compare: bool,
    route: &'static str,
    attempts: Vec<Value>,
    sensitivity: Vec<&'static str>,
}

impl Item {
    fn text(&self) -> Option<&str> {
        self.attempts.first()?.get("text")?.as_str()
    }

    fn record(
        &mut self,
        engine: Engine,
        result: &Outcome<Attempt<Result<Reading, Failure>>>,
        frame: &str,
    ) {
        let mut attempt = json!({"engine":engine,"frame_sha256":frame,"text":null,
            "alternatives":null,"runtime_sha256":null,"calibrated":false});
        let status = match result {
            Outcome::AspectLimit => "aspect_limit",
            Outcome::Attempted(Attempt::Unavailable) => "unavailable",
            Outcome::Attempted(Attempt::Dispatched {
                reply,
                runtime_sha256,
            }) => {
                attempt["runtime_sha256"] = json!(runtime_sha256);
                match reply {
                    Err(e) => {
                        attempt["failure"] = json!(format!("{e:?}"));
                        "failed"
                    }
                    Ok(reading) => {
                        attempt["text"] = json!(reading.text);
                        attempt["alternatives"] = json!(reading.alternatives);
                        if reading.text.as_ref().is_some_and(|s| !s.trim().is_empty()) {
                            "candidate"
                        } else {
                            "unread"
                        }
                    }
                }
            }
        };
        attempt["status"] = json!(status);
        self.status = if self.attempts.is_empty() {
            status
        } else if self.status == "candidate" && status == "candidate" {
            if self.attempts[0]["text"] == attempt["text"] {
                "candidate"
            } else {
                "disagreement"
            }
        } else {
            "failed"
        };
        self.attempts.push(attempt);
    }
}

use crate::report::hex;

impl<'a> LocalGrant<'a> {
    pub fn new(
        png: &'a [u8],
        recognizer: PathBuf,
        vision: PathBuf,
        revcity: Option<RevCity>,
    ) -> Self {
        Self {
            png,
            recognizer,
            vision,
            revcity,
            state: Revocation::new(),
        }
    }
    pub fn revoker(&self) -> Revoker {
        Revoker(self.state.clone())
    }

    /// Consume the grant once. An ordinary failed attempt leaves a review gap;
    /// revocation or changed installations discard the entire result.
    pub fn execute(self) -> Result<(String, Value), Abort> {
        let check = || (!self.state.revoked()).then_some(()).ok_or(Abort::Stale);
        check()?;
        let (mut page, rgb) = decode_color_png(self.png).map_err(|_| Abort::InvalidCrop)?;
        let (mut items, mut report) = regions::analyze(&mut page, &rgb)?;
        check()?;
        let mut workers = BTreeMap::from([(Engine::AppleVision, self.vision)]);
        if let Some(r) = &self.revcity {
            workers.insert(Engine::Revcity, r.worker.clone());
        }
        let jobs = schedule(&page, &mut items, self.revcity.is_some())?;
        let request = json!({"version":1,"page":1,"available":workers.keys().collect::<Vec<_>>(),
            "regions":jobs.iter().map(|(_,r)|r).collect::<Vec<_>>()});
        let source =
            Crop::new(page.width, page.height, &page.pixels).map_err(|_| Abort::InvalidCrop)?;
        let prepared = source.preflight_page(request.to_string().as_bytes())?;
        let grant = PageGrant::with_state(
            prepared,
            workers,
            self.revcity.as_ref().map(|r| r.pin.clone()),
            self.state.clone(),
        )?;
        let result = grant.execute_draft(
            &self.recognizer,
            self.revcity
                .as_ref()
                .map(|r| (r.python.as_path(), r.verifier.as_path())),
            true,
        )?;
        check()?;
        let run = result.execution;
        for (i, (index, _)) in jobs.iter().enumerate() {
            let frame = hex(run.metadata()[i].as_ref().ok_or(Abort::InvalidReport)?);
            for (&engine, outcome) in run.plan().steps[i].engines.iter().zip(&run.outcomes()[i]) {
                items[*index].record(engine, outcome, &frame);
            }
        }
        regions::annotate(&mut items);
        let mut text = String::new();
        for item in items.iter().filter(|r| r.role == "band") {
            if item.status == "candidate" {
                text.push_str(item.text().ok_or(Abort::InvalidReport)?);
            } else {
                text.push_str(&format!("[omitted: band {} — {}]", item.id, item.status));
            }
            if !text.ends_with('\n') {
                text.push('\n');
            }
            for mask in items
                .iter()
                .filter(|m| m.role == "mask" && regions::overlaps(m.bounds, item.bounds))
            {
                text.push_str(&format!(
                    "[omitted: suspected obscuration #{} in band {}]\n",
                    mask.id, item.id
                ));
            }
        }
        report["source_png_sha256"] = json!(hex(&Sha256::digest(self.png).into()));
        report["prepared_gray_sha256"] = json!(hex(&result.page_sha256));
        report["padding"] = json!(PADDING);
        report["launcher_sha256"] = json!(result
            .launchers
            .iter()
            .map(|(k, v)| (k, v.as_ref().map(hex)))
            .collect::<BTreeMap<_, _>>());
        report["truncated"] =
            json!(report["truncated"] == true || items.iter().any(|item| item.status == "limit"));
        report["items"] = json!(items);
        check()?;
        Ok((text, report))
    }
}

fn schedule(page: &Page, items: &mut [Item], compare: bool) -> Result<Vec<(usize, Region)>, Abort> {
    let mut jobs = Vec::new();
    let mut remaining = ATTEMPT_LIMIT;
    // Independent bands always go first. Eligible comparisons consume two slots;
    // no worker outcome can schedule another job or change the route.
    for (i, item) in items.iter_mut().enumerate() {
        if item.route == "skip" {
            continue;
        }
        let rect = item.bounds.map(|v| v as u32);
        if remaining == 0 || padded_size(rect).is_none() {
            item.status = "limit";
            continue;
        }
        let bbox =
            planner_bounds([page.width, page.height], rect).map_err(|_| Abort::InvalidCrop)?;
        let paired = compare && item.compare;
        if paired && remaining < 2 {
            item.status = "limit";
            item.route = "compare_line";
            continue;
        }
        let kind = if paired {
            Kind::UnknownLine
        } else {
            Kind::Print
        };
        item.route = if paired { "compare_line" } else { "vision" };
        remaining -= if paired { 2 } else { 1 };
        jobs.push((
            i,
            Region {
                id: format!("r{}", item.id),
                kind,
                bbox,
            },
        ));
    }
    Ok(jobs)
}
