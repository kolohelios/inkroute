//! One authorized source raster in, one review-only JSON candidate out.
use super::{normal, PageGrant, Revocation, Revoker};
use crate::draft::{Mode, PreparedDraft, RegionKind};
use crate::execution::Abort;
use crate::plan::Engine;
use crate::script::Kind;
use crate::{pixel_bounds, report, Crop};
use serde_json::json;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

/// Trusted host configuration, never sourced from the document.
pub struct RevCity {
    pub worker: PathBuf,
    pub pin: String,
    pub python: PathBuf,
    pub verifier: PathBuf,
}

pub struct DraftOptions {
    pub page: u32,
    pub mode: Mode,
    pub paragraphs: bool,
    /// Propose stacked label/value links without changing OCR or line order.
    pub field_pairs: bool,
    /// Propose aligned label/value links across a detected column gutter.
    pub side_fields: bool,
    /// Permit one unpaired interior label in a side-fields v2 report.
    pub allow_missing_value: bool,
    pub deskew: bool,
    pub recognizer: PathBuf,
    pub vision: Option<PathBuf>,
    pub revcity: Option<RevCity>,
}

impl DraftOptions {
    /// Validate mode and trusted path syntax without inspecting the filesystem.
    pub fn valid(&self) -> bool {
        let executable = |p: &Path| normal(p) && p != Path::new("/");
        if self.page == 0
            || (self.allow_missing_value && !self.side_fields)
            || !executable(&self.recognizer)
            || self.vision.as_deref().is_some_and(|v| !executable(v))
            || (self.deskew && self.mode != Mode::Print)
            || (self.mode == Mode::Compare && (self.vision.is_none() || self.revcity.is_none()))
        {
            return false;
        }
        self.revcity.as_ref().is_none_or(|rev| {
            self.mode != Mode::Print
                && executable(&rev.worker)
                && executable(&rev.python)
                && executable(&rev.verifier)
                && rev.worker.ends_with("inkroute-revcity")
                && self.vision.as_ref() != Some(&rev.worker)
                && rev.worker != self.recognizer
                && rev.pin.len() == 64
                && rev.pin.bytes().all(|c| c.is_ascii_hexdigit())
        })
    }
}

/// One-shot authorization for an entire synthetic page. The grant borrows the
/// exact source pixels and owns the mode and worker paths. No caller-supplied
/// proposal, plan, corrected raster or recognition reply enters this path.
pub struct DraftGrant<'a> {
    source: &'a Crop<'a>,
    options: DraftOptions,
    evidence: bool,
    state: Revocation,
}

impl<'a> DraftGrant<'a> {
    /// Issue only after the caller has authorized local synthetic processing.
    pub fn new(source: &'a Crop<'a>, options: DraftOptions) -> Result<Self, Abort> {
        if !options.valid() {
            return Err(Abort::InvalidPlan);
        }
        if source.width > 10_000 || source.height > 10_000 {
            return Err(Abort::InvalidCrop);
        }
        Ok(Self {
            source,
            options,
            evidence: false,
            state: Revocation::new(),
        })
    }

    /// Authorize evidence only on the existing RevCity schedule. This does not
    /// add an engine, change segmentation, or select a comparison winner.
    pub fn with_revcity_evidence(mut self) -> Result<Self, Abort> {
        if self.options.revcity.is_none() || self.options.mode == Mode::Print {
            return Err(Abort::InvalidPlan);
        }
        self.evidence = true;
        Ok(self)
    }

    pub fn revoker(&self) -> Revoker {
        Revoker(self.state.clone())
    }

    fn check(&self) -> Result<(), Abort> {
        (!self.state.revoked()).then_some(()).ok_or(Abort::Stale)
    }

    /// Return compact UTF-8 JSON with one trailing LF. A blocked page still
    /// yields layout for review. The host owns the deadline and must recheck
    /// revocation before displaying or saving the returned candidate.
    pub fn execute_local(self) -> Result<Vec<u8>, Abort> {
        self.check()?;
        let options = &self.options;
        let corrected = options
            .deskew
            .then(|| self.source.deskew())
            .transpose()
            .map_err(|_| Abort::InvalidCrop)?;
        let analysis = match &corrected {
            Some(page) => Crop::new(self.source.width, page.height, &page.pixels)
                .map_err(|_| Abort::InvalidCrop)?,
            None => Crop::new(self.source.width, self.source.height, self.source.pixels)
                .map_err(|_| Abort::InvalidCrop)?,
        };
        self.check()?;
        let draft = analysis
            .prepare_draft(options.mode)
            .map_err(|_| Abort::InvalidCrop)?;
        self.check()?;
        // Preserve the former preparation helper's 128 KiB ceiling including LF.
        if serde_json::to_vec(&draft)
            .map_err(|_| Abort::InvalidPlan)?
            .len()
            >= 128 * 1024
        {
            return Err(Abort::InvalidPlan);
        }
        let result = if draft.reason.is_none() {
            let grant = self.derive(&analysis, &draft)?;
            let verifier = options
                .revcity
                .as_ref()
                .map(|r| (r.python.as_path(), r.verifier.as_path()));
            Some(grant.execute_draft(&options.recognizer, verifier, self.evidence)?)
        } else {
            None
        };
        self.check()?;
        let bytes = report::assemble(
            self.source,
            &analysis,
            corrected.as_ref(),
            options,
            &draft,
            result.as_ref(),
            self.evidence,
        )?;
        self.check()?;
        Ok(bytes)
    }

    fn derive<'p>(
        &self,
        page: &'p Crop<'p>,
        draft: &PreparedDraft,
    ) -> Result<PageGrant<'p>, Abort> {
        let mut workers = BTreeMap::new();
        if let Some(path) = &self.options.vision {
            workers.insert(Engine::AppleVision, path.clone());
        }
        let pin = self.options.revcity.as_ref().map(|rev| {
            workers.insert(Engine::Revcity, rev.worker.clone());
            rev.pin.clone()
        });
        // Recheck the planner round trip and script route against the detection
        // and its unpadded pixels before granting any child work.
        if draft.regions.len() != draft.layout.lines.len() {
            return Err(Abort::InvalidPlan);
        }
        let mut regions = Vec::with_capacity(draft.regions.len());
        for (i, (region, &bounds)) in draft.regions.iter().zip(&draft.layout.lines).enumerate() {
            self.check()?;
            if pixel_bounds([page.width, page.height], region.bbox) != Some(bounds) {
                return Err(Abort::InvalidCrop);
            }
            let kind = match self.options.mode {
                Mode::Print => RegionKind::Print,
                Mode::Compare => RegionKind::UnknownLine,
                Mode::Script => {
                    let label = page
                        .classify_draft_line(bounds)
                        .map_err(|_| Abort::InvalidCrop)?;
                    if draft.classifications.get(i) != Some(&label) {
                        return Err(Abort::InvalidPlan);
                    }
                    match label.kind {
                        Kind::Print => RegionKind::Print,
                        Kind::CursiveLine => RegionKind::CursiveLine,
                        Kind::Unknown => RegionKind::Mixed,
                    }
                }
            };
            if region.kind != kind
                || region.origin != "detected"
                || region.id != format!("line-{}", i + 1)
            {
                return Err(Abort::InvalidPlan);
            }
            regions.push(json!({"id":region.id,"kind":kind,"bbox":region.bbox}));
        }
        let request = json!({"version":1,"page":self.options.page,"regions":regions,
            "available":workers.keys().collect::<Vec<_>>()});
        let schedule = page.preflight_page(request.to_string().as_bytes())?;
        PageGrant::with_state(schedule, workers, pin, self.state.clone())
    }
}
