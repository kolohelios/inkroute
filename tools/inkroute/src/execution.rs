//! Ordered execution for an authorized page. The host owns the grant, trusted
//! workers, verification, cancellation during I/O and attempt provenance.

use crate::layout::Rect;
use crate::plan::{validated, Engine, Plan};
use crate::{pixel_bounds, Crop, MAX_PIXELS};

pub(crate) const ATTEMPT_LIMIT: usize = 32;
#[cfg(feature = "draft-cli")]
pub(crate) const TRANSCRIPTION_BATCHES: usize = 3;
pub const PADDING: u32 = 12;
const REVCITY_ASPECT: u32 = 16;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Abort {
    InvalidPlan,
    InvalidCrop,
    AttemptLimit,
    InvalidReport,
    /// The host can no longer vouch for the grant, input or installation.
    Stale,
}

/// One slot per planned engine. A worker failure is an attempted outcome,
/// not an instruction to retry, select an alternative or discard other lines.
#[derive(Debug, PartialEq, Eq)]
pub enum Outcome<T> {
    Attempted(T),
    /// Report as unavailable without dispatch or a verified runtime digest.
    AspectLimit,
}

/// Only the inward-rounded pixels and a constant white border reach OCR.
pub struct Frame {
    pub bounds: Rect,
    pub width: u32,
    pub height: u32,
    pub pixels: Vec<u8>,
}

struct Job {
    bounds: Rect,
    size: [u32; 2],
}

/// An immutable schedule bound to the original pixels. Not a grant.
pub struct PreparedPage<'a> {
    pub(crate) page: &'a Crop<'a>,
    plan: Plan,
    jobs: Vec<Option<Job>>,
}

#[derive(Debug)]
pub struct Execution<M, T> {
    plan: Plan,
    metadata: Vec<Option<M>>,
    outcomes: Vec<Vec<Outcome<T>>>,
}

impl<M, T> Execution<M, T> {
    pub fn plan(&self) -> &Plan {
        &self.plan
    }

    /// One host-defined provenance record per crop, including aspect refusals.
    pub fn metadata(&self) -> &[Option<M>] {
        &self.metadata
    }

    /// Aligned with plan steps, then with each step's engine list.
    pub fn outcomes(&self) -> &[Vec<Outcome<T>>] {
        &self.outcomes
    }
}

pub(crate) fn padded_size([_, _, w, h]: Rect) -> Option<[u32; 2]> {
    let width = w.checked_add(2 * PADDING)?;
    let height = h.checked_add(2 * PADDING)?;
    (u64::from(width) * u64::from(height) <= MAX_PIXELS as u64).then_some([width, height])
}

impl Crop<'_> {
    /// Route a trusted host's v1 planner request, never a caller-supplied plan.
    /// Validate every dispatch before the host consumes a grant or runs workers.
    pub fn preflight_page(&self, request: &[u8]) -> Result<PreparedPage<'_>, Abort> {
        let plan = validated(request).map_err(|_| Abort::InvalidPlan)?;
        let mut jobs = Vec::with_capacity(plan.steps.len());
        let mut count = 0;
        for step in &plan.steps {
            if step.engines.is_empty() {
                jobs.push(None);
                continue;
            }
            count += step.engines.len();
            if count > ATTEMPT_LIMIT {
                return Err(Abort::AttemptLimit);
            }
            let bounds = pixel_bounds([self.width, self.height], step.region.bbox)
                .ok_or(Abort::InvalidCrop)?;
            let size = padded_size(bounds).ok_or(Abort::InvalidCrop)?;
            jobs.push(Some(Job { bounds, size }));
        }
        Ok(PreparedPage {
            page: self,
            plan,
            jobs,
        })
    }

    // Only the whole-page transcription policy may combine batches. Validate
    // each against the ordinary cap, then bind them to ONE supervised grant.
    // This keeps the original launcher baselines and revocation state across
    // batch boundaries; even a late failure withholds every earlier reading.
    #[cfg(feature = "draft-cli")]
    pub(crate) fn preflight_transcription(
        &self,
        batches: &[Vec<u8>],
    ) -> Result<PreparedPage<'_>, Abort> {
        if batches.len() > TRANSCRIPTION_BATCHES {
            return Err(Abort::AttemptLimit);
        }
        let (first, rest) = batches.split_first().ok_or(Abort::InvalidPlan)?;
        let mut page = self.preflight_page(first)?;
        for request in rest {
            let next = self.preflight_page(request)?;
            if next.plan.page != page.plan.page
                || next.plan.available != page.plan.available
                || next.plan.steps.iter().any(|step| {
                    page.plan
                        .steps
                        .iter()
                        .any(|s| s.region.id == step.region.id)
                })
            {
                return Err(Abort::InvalidPlan);
            }
            page.plan.steps.extend(next.plan.steps);
            page.jobs.extend(next.jobs);
        }
        Ok(page)
    }

    /// Rebuild a primary frame for an independently authorized line reader.
    #[cfg(feature = "draft-cli")]
    pub(crate) fn line_frame(&self, bounds: Rect) -> Option<Frame> {
        let [x, y, w, h] = bounds;
        if w == 0 || h == 0 || x.checked_add(w)? > self.width || y.checked_add(h)? > self.height {
            return None;
        }
        Some(self.frame(Job {
            bounds,
            size: padded_size(bounds)?,
        }))
    }

    // Jobs are constructed only for nonempty rectangles inside this page.
    fn frame(&self, job: Job) -> Frame {
        let [x, y, w, h] = job.bounds;
        let [width, height] = job.size;
        let mut pixels = vec![255; (width * height) as usize];
        for row in 0..h {
            let src = ((y + row) * self.width + x) as usize;
            let dst = ((PADDING + row) * width + PADDING) as usize;
            pixels[dst..dst + w as usize].copy_from_slice(&self.pixels[src..src + w as usize]);
        }
        Frame {
            bounds: job.bounds,
            width,
            height,
            pixels,
        }
    }
}

impl PreparedPage<'_> {
    /// Baseline every engine in the steps before execution, even if a padded
    /// crop will exceed the RevCity aspect limit.
    pub fn plan(&self) -> &Plan {
        &self.plan
    }

    /// After authorization, capture provenance once per frame, then run its
    /// attempts in order. No frames are retained across steps. Indices are zero-based.
    ///
    /// `current` is a cooperative checkpoint, not authorization. `attempt` must
    /// itself guard launch, supervise work, and return `Err(Abort::Stale)` on
    /// revocation or integrity failure. Keep candidates private until the entire
    /// call succeeds and the host rechecks the grant.
    pub fn execute<M, T>(
        self,
        mut current: impl FnMut() -> bool,
        mut provenance: impl FnMut(&Frame) -> M,
        mut attempt: impl FnMut(usize, Engine, &Frame) -> Result<T, Abort>,
    ) -> Result<Execution<M, T>, Abort> {
        let mut check = || current().then_some(()).ok_or(Abort::Stale);
        let mut outcomes = Vec::with_capacity(self.jobs.len());
        let mut metadata = Vec::with_capacity(self.jobs.len());
        for (index, (step, job)) in self.plan.steps.iter().zip(self.jobs).enumerate() {
            check()?;
            let mut row = Vec::with_capacity(step.engines.len());
            if let Some(job) = job {
                let [w, h] = job.size;
                let frame = self.page.frame(job);
                metadata.push(Some(provenance(&frame)));
                for &engine in &step.engines {
                    check()?;
                    if engine == Engine::Revcity && w.max(h) > REVCITY_ASPECT * w.min(h) {
                        row.push(Outcome::AspectLimit);
                        continue;
                    }
                    let result = attempt(index, engine, &frame)?;
                    check()?;
                    row.push(Outcome::Attempted(result));
                }
            } else {
                metadata.push(None);
            }
            outcomes.push(row);
        }
        check()?;
        Ok(Execution {
            plan: self.plan,
            metadata,
            outcomes,
        })
    }
}
