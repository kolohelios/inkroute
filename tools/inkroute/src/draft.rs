//! Native draft preparation. This does not authorize or dispatch recognition.

use serde::Serialize;

use crate::layout::{Grid, Invalid, Rect, Status};
use crate::script::{Classification, Kind};
use crate::{pixel_bounds, Crop, MAX_PIXELS};

const SCALE: u32 = 10_000;
const UNCOVERED_LIMIT: usize = 4096;
const ATTEMPT_LIMIT: usize = 32;
const COMPARE_LINE_LIMIT: usize = ATTEMPT_LIMIT / 2;
const PADDING: u32 = 12;

#[derive(Debug, Eq, PartialEq, Copy, Clone)]
pub enum Mode {
    Print,
    Script,
    Compare,
}

#[derive(Debug, Eq, PartialEq, Copy, Clone, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Reason {
    Unsplit,
    LayoutLimit,
    UnresolvedColumns,
    UnresolvedGrid,
    NoLines,
    AttemptLimit,
    CropLimit,
}

#[derive(Debug, Eq, PartialEq, Copy, Clone, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum RegionKind {
    Print,
    CursiveLine,
    Mixed,
    UnknownLine,
}

#[derive(Debug, Serialize)]
pub struct Region {
    pub id: String,
    pub kind: RegionKind,
    pub origin: &'static str,
    pub bbox: [u16; 4],
}

#[derive(Debug, Serialize)]
pub struct DraftLayout {
    pub status: Status,
    pub lines: Vec<Rect>,
    pub uncovered: Vec<Rect>,
    pub faint: Vec<Rect>,
    pub gutter: Option<[u32; 2]>,
    pub grid: Option<Grid>,
}

#[derive(Debug, Serialize)]
pub struct PreparedDraft {
    pub layout: DraftLayout,
    pub baseline: &'static str,
    pub reason: Option<Reason>,
    pub regions: Vec<Region>,
    /// In region order in script mode; empty in other modes or on refusal.
    pub classifications: Vec<Classification>,
}

fn planner_bounds(page: [u32; 2], rect: Rect) -> Result<[u16; 4], Invalid> {
    fn axis(start: u32, length: u32, size: u32) -> Option<(u16, u16)> {
        let end = start.checked_add(length)?;
        if length == 0 || end > size {
            return None;
        }
        // Round outward so the planner's inward rounding recovers the pixels.
        let left = start * SCALE / size;
        let right = (end * SCALE).div_ceil(size);
        Some((left as u16, (right - left) as u16))
    }

    let [x, y, w, h] = rect;
    let (left, width) = axis(x, w, page[0]).ok_or(Invalid::Scope)?;
    let (top, height) = axis(y, h, page[1]).ok_or(Invalid::Scope)?;
    let bbox = [left, top, width, height];
    if pixel_bounds(page, bbox) != Some(rect) {
        return Err(Invalid::Scope);
    }
    Ok(bbox)
}

impl Crop<'_> {
    /// Prepare review-only layout and planner regions for an entire upright page.
    pub fn prepare_draft(&self, mode: Mode) -> Result<PreparedDraft, Invalid> {
        let page = [self.width, self.height];
        if self.width > SCALE || self.height > SCALE {
            return Err(Invalid::Scope);
        }

        let detected = self.segment_print_page()?;
        let review = detected.review;
        let uncovered: Vec<_> = review.uncovered().take(UNCOVERED_LIMIT + 1).collect();
        let layout = if uncovered.len() > UNCOVERED_LIMIT {
            DraftLayout {
                status: Status::LimitReached,
                lines: Vec::new(),
                uncovered: vec![[0, 0, self.width, self.height]],
                faint: Vec::new(),
                gutter: None,
                grid: None,
            }
        } else {
            let lines = review.lines().iter().map(|line| line.bounds).collect();
            DraftLayout {
                status: review.status,
                lines,
                uncovered,
                faint: detected.faint,
                gutter: detected.gutter,
                grid: detected.grid,
            }
        };

        let (baseline, limit) = match mode {
            Mode::Print => ("print-grid-v6", ATTEMPT_LIMIT),
            Mode::Script => ("script-slant-v2", ATTEMPT_LIMIT),
            Mode::Compare => ("compare-lines-v2", COMPARE_LINE_LIMIT),
        };
        let reason = match layout.status {
            Status::Unsplit => Some(Reason::Unsplit),
            Status::LimitReached => Some(Reason::LayoutLimit),
            Status::UnresolvedColumns => Some(Reason::UnresolvedColumns),
            Status::UnresolvedGrid => Some(Reason::UnresolvedGrid),
            Status::Scanned if layout.lines.is_empty() => Some(Reason::NoLines),
            Status::Scanned if layout.lines.len() > limit => Some(Reason::AttemptLimit),
            Status::Scanned
                if layout.lines.iter().any(|&[_, _, w, h]| {
                    u64::from(w + 2 * PADDING) * u64::from(h + 2 * PADDING) > MAX_PIXELS as u64
                }) =>
            {
                Some(Reason::CropLimit)
            }
            Status::Scanned => None,
        };
        let mut draft = PreparedDraft {
            layout,
            baseline,
            reason,
            regions: Vec::new(),
            classifications: Vec::new(),
        };
        if reason.is_some() {
            return Ok(draft);
        }

        for (i, &rect) in draft.layout.lines.iter().enumerate() {
            let bbox = planner_bounds(page, rect)?;
            let kind = match mode {
                Mode::Print => RegionKind::Print,
                Mode::Compare => RegionKind::UnknownLine,
                Mode::Script => {
                    let classification = self.classify_draft_line(rect)?;
                    draft.classifications.push(classification);
                    match classification.kind {
                        Kind::Print => RegionKind::Print,
                        Kind::CursiveLine => RegionKind::CursiveLine,
                        Kind::Unknown => RegionKind::Mixed,
                    }
                }
            };
            draft.regions.push(Region {
                id: format!("line-{}", i + 1),
                kind,
                origin: "detected",
                bbox,
            });
        }
        Ok(draft)
    }

    // The planner round trip has already established that the box fits the page.
    fn classify_draft_line(&self, [x, y, w, h]: Rect) -> Result<Classification, Invalid> {
        let stride = self.width as usize;
        let mut pixels = Vec::with_capacity((w * h) as usize);
        for row in y..y + h {
            let start = row as usize * stride + x as usize;
            pixels.extend_from_slice(&self.pixels[start..start + w as usize]);
        }
        let crop = Crop::new(w, h, &pixels).map_err(|_| Invalid::Scope)?;
        Ok(crop.classify_script())
    }
}
