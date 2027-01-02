//! One explicitly authorized external broker. No network client, key discovery,
//! retry or implicit expansion of a local grant lives here.
#[cfg(test)]
mod tests;

use super::super::{digest, supervision, Dispatch};
use super::{hex, regions, Abort, ATTEMPT_LIMIT, TRANSCRIPTION_BATCHES};
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{path::PathBuf, process::Command, time::Instant};

const MODEL: &str = "qwen/qwen4-max";
const PROVIDER: &str = "alibaba/us-east-1";
const MAX_NANOUSD: u64 = 100_000_000;
const PROMPT: &str = "Transcribe all visible text on this page in reading order. Preserve spelling, case, punctuation and line breaks. Never complete missing words. Return only JSON with one string field \"text\", empty if no text is legible. Keep each table row on a separate line, preserving columns with |. Mark illegible text [unclear] and obscured content [obscured]. Never infer hidden text. Do not expand abbreviations or ditto marks. No commentary.";

/// The operator must authorize the entire page and trust the broker to enforce
/// the route, spend reservation and accounting. A digest is not consent.
pub struct CloudPermit {
    source: String,
    broker: PathBuf,
    pin: String,
}

impl CloudPermit {
    pub fn qwen4_max(source: String, broker: PathBuf, pin: String) -> Result<Self, Abort> {
        if !broker.is_absolute()
            || [&source, &pin].iter().any(|s| {
                s.len() != 64
                    || !s
                        .bytes()
                        .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
            })
        {
            return Err(Abort::InvalidPlan);
        }
        Ok(Self {
            source,
            broker,
            pin,
        })
    }

    fn check_broker(&self) -> Result<(), Abort> {
        if self.broker.canonicalize().ok().as_ref() != Some(&self.broker)
            || hex(&digest::launcher(&self.broker).ok_or(Abort::Stale)?) != self.pin
        {
            return Err(Abort::Stale);
        }
        Ok(())
    }

    pub(super) fn verify(&self, png: &[u8]) -> Result<(), Abort> {
        if self.source != hex(&Sha256::digest(png).into()) {
            return Err(Abort::Stale);
        }
        self.check_broker()
    }

    pub(super) fn compare(
        self,
        report: &Value,
        rgb: &[u8],
        started: Instant,
        dispatch: &Dispatch<'_>,
    ) -> Result<Value, Abort> {
        let mut evidence = json!({
            "policy":"cloud-page-v1", "model":MODEL, "provider":PROVIDER,
            "broker_sha256":self.pin, "source_png_sha256":self.source,
            "max_cost_nanousd":MAX_NANOUSD, "attempts":0, "status":"skipped",
            "mode":null, "text":null, "cost_nanousd":null, "calibrated":false,
            "reason":null, "review_required":true
        });
        if let Some(reason) = skip(report)? {
            evidence["reason"] = json!(reason);
            return Ok(evidence);
        }
        let header = json!({
            "version":1, "model":MODEL, "provider":PROVIDER, "max_cost_nanousd":MAX_NANOUSD,
            "max_tokens":4096, "prompt":PROMPT, "width":report["width"], "height":report["height"],
            "rgb_sha256":hex(&Sha256::digest(rgb).into())
        });
        let mut request = serde_json::to_vec(&header).map_err(|_| Abort::InvalidReport)?;
        request.push(b'\n');
        request.extend_from_slice(rgb);
        let binding = hex(&Sha256::digest(&request).into());
        self.check_broker()?;
        if started.elapsed().as_secs() >= 105 {
            evidence["reason"] = json!("time_budget");
            return Ok(evidence);
        }
        let mut command = Command::new(&self.broker);
        command.arg("--inkroute-cloud-page-v1");
        let reply = supervision::cloud_broker(command, &request, dispatch);
        self.check_broker()?;
        if dispatch.revoked() {
            return Err(Abort::Stale);
        }
        // Once transport begins even a broken connection may have cost money.
        // Never reuse a slot or treat an invalid receipt as an abstention.
        evidence["attempts"] = json!(1);
        evidence["request_sha256"] = json!(binding);
        match reply.ok().and_then(|raw| receipt(&raw, &binding)) {
            None => {
                evidence["status"] = json!("unconfirmed");
                evidence["reason"] = json!("unconfirmed");
            }
            Some(r) if r.mode == "declined" => {
                evidence["status"] = json!("failed");
                evidence["reason"] = json!("broker_declined");
                evidence["cost_nanousd"] = json!(0);
            }
            Some(r) => {
                evidence["status"] = json!(if r.text.trim().is_empty() {
                    "unread"
                } else {
                    "candidate"
                });
                evidence["mode"] = json!(r.mode);
                evidence["cost_nanousd"] = json!(r.cost_nanousd);
                evidence["text"] = json!(r.text);
            }
        }
        Ok(evidence)
    }
}

fn skip(report: &Value) -> Result<Option<&'static str>, Abort> {
    let items = report["items"].as_array().ok_or(Abort::InvalidReport)?;
    let mut readable = false;
    let mut attempts = 0;
    for item in items {
        if item["role"] == "mask" || !item["sensitivity"].as_array().is_some_and(Vec::is_empty) {
            return Ok(Some("protected_context"));
        }
        readable |= item["role"] == "band" && item["status"] == "candidate";
        for list in [
            Some(&item["attempts"]),
            item.get("recovery").map(|r| &r["attempts"]),
        ]
        .into_iter()
        .flatten()
        {
            for attempt in list.as_array().ok_or(Abort::InvalidReport)? {
                attempts += 1;
                if attempt["text"]
                    .as_str()
                    .is_some_and(|s| regions::hints(s).next().is_some())
                {
                    return Ok(Some("protected_context"));
                }
            }
        }
    }
    Ok(if !readable {
        Some("no_readable_band")
    } else if attempts >= TRANSCRIPTION_BATCHES * ATTEMPT_LIMIT {
        Some("attempt_budget")
    } else {
        None
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Receipt {
    version: u8,
    request_sha256: String,
    model: String,
    provider: String,
    mode: String,
    cost_nanousd: u64,
    text: String,
}

fn receipt(raw: &[u8], binding: &str) -> Option<Receipt> {
    if raw.first() != Some(&b'{') {
        return None;
    }
    let r: Receipt = serde_json::from_slice(raw).ok()?;
    let cost_ok = match r.mode.as_str() {
        "live" => (1..=MAX_NANOUSD).contains(&r.cost_nanousd),
        "simulation" => r.cost_nanousd == 0,
        "declined" => r.cost_nanousd == 0 && r.text.is_empty(),
        _ => false,
    };
    (r.version == 1
        && r.request_sha256 == binding
        && r.model == MODEL
        && r.provider == PROVIDER
        && cost_ok
        && r.text.len() <= 64 * 1024
        && !r
            .text
            .chars()
            .any(|c| c.is_control() && !matches!(c, '\n' | '\t' | '\r')))
    .then_some(r)
}
