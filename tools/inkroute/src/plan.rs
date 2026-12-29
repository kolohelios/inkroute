//! Versioned, deterministic section routing. Caller supplies labels, not predictions.
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "snake_case")]
enum Engine {
    AppleVision,
    Revcity,
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum Kind {
    Print,
    CursiveLine,
    UnknownLine,
    Mixed,
    Table,
    NonText,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Region {
    id: String,
    kind: Kind,
    // Upright original; x, y, width and height in hundredths of a percent.
    bbox: [u16; 4],
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    version: u16,
    page: u32,
    available: Vec<Engine>,
    regions: Vec<Region>,
}

#[derive(Serialize)]
#[serde(rename_all = "snake_case")]
enum Action {
    Recognize,
    Compare,
    Segment,
    Manual,
    Skip,
}

#[derive(Serialize)]
struct Step {
    region: Region,
    action: Action,
    engines: Vec<Engine>,
    missing: Vec<Engine>,
}

#[derive(Serialize)]
struct Plan {
    version: u16,
    policy: &'static str,
    page: u32,
    review_required: bool,
    steps: Vec<Step>,
}

fn route(region: Region, available: &BTreeSet<Engine>) -> Step {
    use Engine::{AppleVision, Revcity};
    let (action, required): (_, &[Engine]) = match region.kind {
        Kind::Print => (Action::Recognize, &[AppleVision]),
        Kind::CursiveLine => (Action::Recognize, &[Revcity]),
        Kind::UnknownLine => (Action::Compare, &[AppleVision, Revcity]),
        Kind::Mixed | Kind::Table => (Action::Segment, &[]),
        Kind::NonText => (Action::Skip, &[]),
    };
    let missing: Vec<_> = required
        .iter()
        .copied()
        .filter(|e| !available.contains(e))
        .collect();
    // Never silently downgrade comparison to a single reading or substitute an engine.
    let (action, engines) = if missing.is_empty() {
        (action, required.to_vec())
    } else {
        (Action::Manual, vec![])
    };
    Step {
        region,
        action,
        engines,
        missing,
    }
}

pub(super) fn build(bytes: &[u8]) -> Result<String, &'static str> {
    // Serde also accepts positional structs and externally tagged unit variants
    // like {"print":null}. Require the v1 shapes before typed decoding. Decode
    // the original bytes again below so duplicate fields are still rejected.
    let shape: serde_json::Value = serde_json::from_slice(bytes).map_err(|_| "invalid_json")?;
    if !shape["available"]
        .as_array()
        .is_some_and(|engines| engines.iter().all(|engine| engine.is_string()))
        || !shape["regions"]
            .as_array()
            .is_some_and(|rows| rows.iter().all(|r| r.is_object() && r["kind"].is_string()))
    {
        return Err("invalid_request");
    }
    let request: Request = serde_json::from_slice(bytes).map_err(|_| "invalid_request")?;
    if request.version != 1 {
        return Err("unsupported_version");
    }
    let available: BTreeSet<_> = request.available.iter().copied().collect();
    if request.page == 0
        || !(1..=512).contains(&request.regions.len())
        || available.len() != request.available.len()
    {
        return Err("invalid_request");
    }
    let mut ids = BTreeSet::new();
    for r in &request.regions {
        let [x, y, w, h] = r.bbox.map(u32::from);
        if !(1..=64).contains(&r.id.len())
            || !r
                .id
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
            || !ids.insert(&r.id)
            || w == 0
            || h == 0
            || x + w > 10_000
            || y + h > 10_000
        {
            return Err("invalid_region");
        }
    }
    let plan = Plan {
        version: 1,
        policy: "local-lines-v1",
        page: request.page,
        review_required: true,
        steps: request
            .regions
            .into_iter()
            .map(|r| route(r, &available))
            .collect(),
    };
    serde_json::to_string(&plan).map_err(|_| "encoding_failed")
}
