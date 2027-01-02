//! One local page grant for independent transcription and structured evidence.
//! The host authorizes the entire page, including sensitive material, before use.
mod alignment;
mod cloud;
pub use cloud::CloudPermit;
mod handwriting;
mod historical;
mod paper;
mod recovery;
mod regions;
mod visual;
use super::{Attempt, PageGrant, Reading, RevCity, Revocation, Revoker};
use crate::draft::planner_bounds;
use crate::execution::{
    padded_size, Abort, Outcome, ATTEMPT_LIMIT, PADDING, TRANSCRIPTION_BATCHES,
};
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
    handwriting: Option<handwriting::Installation>,
    historical: Option<handwriting::Installation>,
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
    #[serde(skip_serializing_if = "Option::is_none")]
    limit_reason: Option<&'static str>,
    #[serde(skip)]
    compare: bool,
    #[serde(skip)]
    cursive: bool,
    #[serde(skip)]
    mixed_line: bool,
    route: &'static str,
    attempts: Vec<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    recovery: Option<recovery::Evidence>,
    #[serde(skip_serializing_if = "Option::is_none")]
    revcity_word_differences: Option<Value>,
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
        if engine == Engine::Revcity && status == "candidate" {
            if let (Some(vision), Some(other)) = (self.text(), attempt["text"].as_str()) {
                self.revcity_word_differences = Some(handwriting::differences(vision, other));
            }
        }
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
            handwriting: None,
            historical: None,
            state: Revocation::new(),
        }
    }
    pub fn revoker(&self) -> Revoker {
        Revoker(self.state.clone())
    }

    /// Consume the grant once. An ordinary failed attempt leaves a review gap;
    /// revocation or changed installations discard the entire result.
    pub fn execute(self) -> Result<(String, Value), Abort> {
        self.run(None)
    }

    /// Separately authorize a single whole-page comparison after local work.
    pub fn execute_with_cloud(self, permit: CloudPermit) -> Result<(String, Value), Abort> {
        self.run(Some(permit))
    }

    fn run(self, cloud: Option<CloudPermit>) -> Result<(String, Value), Abort> {
        let started = std::time::Instant::now();
        let check = || (!self.state.revoked()).then_some(()).ok_or(Abort::Stale);
        check()?;
        let (mut page, rgb) = decode_color_png(self.png).map_err(|_| Abort::InvalidCrop)?;
        if let Some(permit) = &cloud {
            permit.verify(self.png)?;
        }
        let (mut items, mut report) = regions::analyze(&mut page, &rgb)?;
        check()?;
        for runtime in self.handwriting.iter().chain(&self.historical) {
            runtime.verify(&super::Dispatch(&self.state))?;
        }
        let mut workers = BTreeMap::from([(Engine::AppleVision, self.vision.clone())]);
        if let Some(r) = &self.revcity {
            workers.insert(Engine::Revcity, r.worker.clone());
        }
        let batches = schedule(&page, &mut items, self.revcity.is_some())?;
        let requests: Vec<_> = batches
            .iter()
            .map(|batch| {
                json!({
                    "version":1,"page":1,"available":workers.keys().collect::<Vec<_>>(),
                    "regions":batch.jobs.iter().map(|(_,r)|r).collect::<Vec<_>>()
                })
                .to_string()
                .into_bytes()
            })
            .collect();
        report["budget"] = json!({"attempts_per_batch":ATTEMPT_LIMIT,"max_batches":TRANSCRIPTION_BATCHES,
            "max_comparisons":COMPARISONS,"batch_attempts":batches.iter().map(|b|b.attempts).collect::<Vec<_>>()});
        let source =
            Crop::new(page.width, page.height, &page.pixels).map_err(|_| Abort::InvalidCrop)?;
        let prepared = source.preflight_transcription(&requests)?;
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
        for (i, (index, _)) in batches.iter().flat_map(|b| &b.jobs).enumerate() {
            let frame = hex(run.metadata()[i].as_ref().ok_or(Abort::InvalidReport)?);
            for (&engine, outcome) in run.plan().steps[i].engines.iter().zip(&run.outcomes()[i]) {
                items[*index].record(engine, outcome, &frame);
            }
        }
        regions::annotate(&mut items);
        let spare = (TRANSCRIPTION_BATCHES - batches.len()) * ATTEMPT_LIMIT + ATTEMPT_LIMIT
            - batches.last().ok_or(Abort::InvalidPlan)?.attempts;
        report["recovery"] = self.recover(&page, &mut items, &result.launchers, spare, started)?;
        check()?;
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
        if let Some(permit) = cloud {
            let dispatch = super::Dispatch(&self.state);
            let mut comparison = permit.compare(&report, &rgb, started, &dispatch)?;
            if comparison["status"] == "candidate" {
                let reading = comparison["text"].as_str().ok_or(Abort::InvalidReport)?;
                comparison["alignment"] = alignment::align(&report["items"], reading);
            }
            report["cloud"] = comparison;
            report["cloud_allowed"] = json!(true);
            check()?;
        }
        Ok((text, report))
    }
}

// Preserve the original maximum number of costly paired reads per page.
const COMPARISONS: usize = ATTEMPT_LIMIT / 2;

#[derive(Default)]
struct Batch {
    attempts: usize,
    jobs: Vec<(usize, Region)>,
}

fn schedule(page: &Page, items: &mut [Item], compare: bool) -> Result<Vec<Batch>, Abort> {
    let mut batches = vec![Batch::default()];
    let mut comparisons = 0;
    // Independent bands always go first. Eligible comparisons consume two slots;
    // recovery never displaces any job in this primary plan.
    for (i, item) in items.iter_mut().enumerate() {
        if item.route == "skip" {
            continue;
        }
        let rect = item.bounds.map(|v| v as u32);
        let paired = compare && item.compare;
        item.route = if paired { "compare_line" } else { "vision" };
        let slots = if paired { 2 } else { 1 };
        let full = batches
            .last()
            .is_some_and(|b| b.attempts + slots > ATTEMPT_LIMIT);
        item.limit_reason = if padded_size(rect).is_none() {
            Some("crop_pixels")
        } else if paired && comparisons == COMPARISONS {
            Some("comparisons")
        } else if full && batches.len() == TRANSCRIPTION_BATCHES {
            Some("attempts")
        } else {
            None
        };
        if item.limit_reason.is_some() {
            item.status = "limit";
            continue;
        }
        // Never split a comparison or silently downgrade it to a single reader.
        if full {
            batches.push(Batch::default());
        }
        let batch = batches.last_mut().ok_or(Abort::InvalidPlan)?;
        let bbox =
            planner_bounds([page.width, page.height], rect).map_err(|_| Abort::InvalidCrop)?;
        let kind = if paired {
            Kind::UnknownLine
        } else {
            Kind::Print
        };
        comparisons += usize::from(paired);
        batch.attempts += slots;
        batch.jobs.push((
            i,
            Region {
                id: format!("r{}", item.id),
                kind,
                bbox,
            },
        ));
    }
    Ok(batches)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn comparisons_stay_together_and_keep_their_own_ceiling() {
        let page = Page {
            width: 20,
            height: 10,
            pixels: vec![255; 200],
        };
        let mut items = Vec::new();
        for i in 0..49 {
            regions::add(&mut items, "text", i + 1, [0, 0, 20, 10]);
            items[i].compare = (31..48).contains(&i);
        }
        let batches = schedule(&page, &mut items, true).unwrap();
        assert_eq!(
            batches.iter().map(|b| b.attempts).collect::<Vec<_>>(),
            [31, 32, 1]
        );
        assert_eq!(batches[1].jobs.len(), 16);
        assert_eq!(batches[1].jobs[0].0, 31);
        assert_eq!(items[47].limit_reason, Some("comparisons"));
        assert_eq!(batches[2].jobs[0].0, 48);
    }

    #[test]
    fn batches_share_one_preflight_and_cancellation_boundary() {
        let crop = Crop::new(1, 1, &[0]).unwrap();
        let request = |prefix: &str, n: usize| {
            json!({"version":1,"page":1,"available":["apple_vision"],
            "regions":(0..n).map(|i|json!({"id":format!("{prefix}{i}"),"kind":"print","bbox":[0,0,10000,10000]})).collect::<Vec<_>>()
        }).to_string().into_bytes()
        };
        let first = request("a", 32);
        assert_eq!(
            crop.preflight_transcription(&[first.clone(), request("a", 1)])
                .err(),
            Some(Abort::InvalidPlan)
        );
        assert_eq!(
            crop.preflight_transcription(&[first.clone(), request("b", 33)])
                .err(),
            Some(Abort::AttemptLimit)
        );
        assert_eq!(
            crop.preflight_transcription(&vec![first.clone(); 4]).err(),
            Some(Abort::AttemptLimit)
        );
        let prepared = crop
            .preflight_transcription(&[first, request("b", 1)])
            .unwrap();
        let calls = std::cell::Cell::new(0);
        let result = prepared.execute(
            || calls.get() < 32,
            |_| (),
            |_, _, _| {
                calls.set(calls.get() + 1);
                Ok(())
            },
        );
        assert_eq!(calls.get(), 32);
        assert_eq!(result.unwrap_err(), Abort::Stale);
    }
}
