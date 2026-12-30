//! Review-only projection baseline for upright synthetic crops. No OCR or labeling.
use crate::{pixel_bounds, Crop};
use std::ops::Range;

mod grid;
pub use grid::Grid;

/// Half-open `[left, top, width, height]` in upright original pixels.
pub type Rect = [u32; 4];
const LIMIT: usize = 512;
const FAINT_INK: u8 = 208;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Layout {
    Mixed,
    RuledTable,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Invalid {
    Scope,
    Manual,
}

/// `Scanned` describes detector execution, not completeness or text presence.
#[derive(Debug, PartialEq, Eq, serde::Serialize)]
pub enum Status {
    Scanned,
    UnresolvedGrid,
    UnresolvedColumns,
    Unsplit,
    LimitReached,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Line {
    pub bounds: Rect,
    /// Index in `Review::cells` for table lines, otherwise absent.
    pub cell: Option<usize>,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Review {
    pub status: Status,
    pub cells: Vec<Rect>,
    pub suppressed: usize,
    scope: Rect,
    manual: Vec<Rect>,
    lines: Vec<Line>,
}

#[derive(Debug, PartialEq, Eq)]
pub struct PrintPage {
    pub review: Review,
    /// Additional faint proposals, also included in `review.lines()`.
    pub faint: Vec<Rect>,
    /// Half-open horizontal interval of an accepted gutter, in page pixels.
    pub gutter: Option<[u32; 2]>,
    /// Accepted ruled table, in original page pixels.
    pub grid: Option<Grid>,
}

impl PrintPage {
    fn empty(scope: Rect, status: Status) -> Self {
        Self {
            review: Review {
                status,
                cells: Vec::new(),
                suppressed: 0,
                scope,
                manual: Vec::new(),
                lines: Vec::new(),
            },
            faint: Vec::new(),
            gutter: None,
            grid: None,
        }
    }
}

impl Review {
    /// Caller order is retained so the host can keep its original IDs and labels.
    pub fn manual(&self) -> &[Rect] {
        &self.manual
    }

    /// Proposed order only. Manual boxes are not spliced into this sequence.
    pub fn lines(&self) -> &[Line] {
        &self.lines
    }

    fn propose(&mut self, bounds: Rect, cell: Option<usize>) -> Result<(), Status> {
        if bounds == self.scope {
            return Err(Status::Unsplit);
        }
        if self.manual.len() + self.lines.len() + self.suppressed >= LIMIT {
            return Err(Status::LimitReached);
        }
        if self.manual.iter().any(|&r| overlaps(r, bounds)) {
            self.suppressed += 1;
        } else {
            self.lines.push(Line { bounds, cell });
        }
        Ok(())
    }

    /// Exact complement of the union of manual and proposed boxes. Sweep only
    /// rectangle edges, not pixels. A table cell alone never counts as covered.
    pub fn uncovered(&self) -> impl Iterator<Item = Rect> + '_ {
        let [x, y, w, h] = self.scope;
        let boxes = self
            .manual
            .iter()
            .chain(self.lines.iter().map(|l| &l.bounds));
        let mut edges = vec![y, y + h];
        for &[_, top, _, height] in boxes.clone() {
            edges.extend([top, top + height]);
        }
        edges.sort_unstable();
        edges.dedup();
        let mut top = y;
        edges.into_iter().skip(1).flat_map(move |bottom| {
            let mut spans: Vec<_> = boxes
                .clone()
                .filter(|r| r[1] <= top && top < r[1] + r[3])
                .map(|r| (r[0], r[0] + r[2]))
                .collect();
            spans.sort_unstable();
            let mut gaps = Vec::new();
            let mut left = x;
            for (start, end) in spans.into_iter().chain([(x + w, x + w)]) {
                if left < start {
                    gaps.push([left, top, start - left, bottom - top]);
                }
                left = left.max(end);
            }
            top = bottom;
            gaps
        })
    }
}

fn overlaps([x, y, w, h]: Rect, [a, b, c, d]: Rect) -> bool {
    x < a + c && a < x + w && y < b + d && b < y + h
}

impl Crop<'_> {
    /// The crop must match the inward-rounded planner bbox on `page` exactly.
    /// Manual rectangles are already in original pixels, not local coordinates.
    ///
    /// ```
    /// use inkroute::{Crop, layout::{Layout, Status}};
    /// let pixels = [255, 0, 0, 255, 255, 255, 255, 255];
    /// let crop = Crop::new(4, 2, &pixels).unwrap();
    /// let review = crop.segment([8, 4], [2500, 5000, 5000, 5000], Layout::Mixed, &[]).unwrap();
    /// assert_eq!(review.status, Status::Scanned);
    /// assert_eq!(review.lines()[0].bounds, [3, 2, 2, 1]);
    /// ```
    pub fn segment(
        &self,
        page: [u32; 2],
        bbox: [u16; 4],
        layout: Layout,
        manual: &[Rect],
    ) -> Result<Review, Invalid> {
        let scope @ [x, y, w, h] = pixel_bounds(page, bbox).ok_or(Invalid::Scope)?;
        if (w, h) != (self.width, self.height) {
            return Err(Invalid::Scope);
        }
        if manual.len() > LIMIT
            || manual.iter().any(|&[a, b, c, d]| {
                c == 0
                    || d == 0
                    || a < x
                    || b < y
                    || a.checked_add(c).is_none_or(|end| end > x + w)
                    || b.checked_add(d).is_none_or(|end| end > y + h)
            })
        {
            return Err(Invalid::Manual);
        }
        let mut review = Review {
            status: Status::Scanned,
            cells: Vec::new(),
            suppressed: 0,
            scope,
            manual: manual.to_vec(),
            lines: Vec::new(),
        };
        if let Err(status) = self.scan(layout, &mut review) {
            // Never present a detector prefix as if later cells had been visited.
            review.status = status;
            review.cells.clear();
            review.lines.clear();
            review.suppressed = 0;
        }
        Ok(review)
    }

    /// Analyze an upright, single-column print page for an experimental draft.
    /// The crop is the entire page; coordinates are page pixels. Returns the review
    /// and just the additional faint proposals, both in top-down order.
    /// `Review::uncovered` accounts for both primary and faint proposals.
    pub fn segment_print(&self) -> Result<(Review, Vec<Rect>), Invalid> {
        let mut review = self.segment(
            [self.width, self.height],
            [0, 0, 10_000, 10_000],
            Layout::Mixed,
            &[],
        )?;
        let mut faint = Vec::new();
        if review.status != Status::Scanned {
            return Ok((review, faint));
        }

        let budget = LIMIT - review.lines.len();
        let mut top = 0;
        for [_, bottom, _, height] in review
            .lines
            .iter()
            .map(|line| line.bounds)
            .chain(std::iter::once([0, self.height, 0, 0]))
        {
            if let Err(status) = self.faint_gap(top..bottom, budget, &mut faint) {
                review.status = status;
                review.lines.clear();
                faint.clear();
                return Ok((review, faint));
            }
            top = bottom + height;
        }

        review
            .lines
            .extend(faint.iter().map(|&bounds| Line { bounds, cell: None }));
        review.lines.sort_unstable_by_key(|line| line.bounds[1]);
        Ok((review, faint))
    }

    /// Analyze an upright draft page, trying a ruled table before a full-height gutter.
    /// Table cells are visited row-major; columns are visited left before right.
    pub fn segment_print_page(&self) -> Result<PrintPage, Invalid> {
        let scope = [0, 0, self.width, self.height];
        match self.print_grid() {
            Ok(Some(grid)) => return self.segment_print_grid(scope, grid),
            Ok(None) => (),
            Err(status) => return Ok(PrintPage::empty(scope, status)),
        }
        let [left_end, right_start] = match self.print_gutter() {
            Ok(Some(gutter)) => gutter,
            Ok(None) => {
                let (review, faint) = self.segment_print_column(0..self.width)?;
                return Ok(PrintPage {
                    review,
                    faint,
                    gutter: None,
                    grid: None,
                });
            }
            Err(status) => return Ok(PrintPage::empty(scope, status)),
        };
        let (mut left, mut faint) = self.segment_print_column(0..left_end)?;
        let (mut right, mut right_faint) = self.segment_print_column(right_start..self.width)?;
        // The per-column reviews already count faint proposals in their lines.
        if left.status == Status::LimitReached
            || right.status == Status::LimitReached
            || left.lines.len() + right.lines.len() > LIMIT
        {
            return Ok(PrintPage::empty(scope, Status::LimitReached));
        }
        let extents = primary_extent(&left, &faint).zip(primary_extent(&right, &right_faint));
        if !extents.is_some_and(|(a, b)| a.start < b.end && b.start < a.end) {
            return Ok(PrintPage::empty(scope, Status::UnresolvedColumns));
        }

        for bounds in right
            .lines
            .iter_mut()
            .map(|line| &mut line.bounds)
            .chain(&mut right_faint)
        {
            bounds[0] += right_start;
        }
        left.scope = scope;
        left.lines.extend(right.lines);
        faint.extend(right_faint);
        Ok(PrintPage {
            review: left,
            faint,
            gutter: Some([left_end, right_start]),
            grid: None,
        })
    }

    fn print_gutter(&self) -> Result<Option<[u32; 2]>, Status> {
        let min_gap = self.width.div_ceil(12).max(24);
        let min_side = self.width.div_ceil(6);
        if self.width < min_gap + 2 * min_side {
            return Ok(None);
        }
        let has_ink = |x: u32| {
            self.pixels[x as usize..]
                .iter()
                .step_by(self.width as usize)
                .any(|&p| p < FAINT_INK)
        };
        // Visit each column at most once, retaining only the current run and
        // the first qualifying gutter. Exterior paper margins cannot qualify.
        let mut ink = (0..self.width).filter(|&x| has_ink(x));
        let (Some(first), Some(last)) = (ink.next(), ink.next_back()) else {
            return Ok(None);
        };
        let mut start = None;
        let mut gutter = None;
        for x in first + 1..=last {
            if x != last && !has_ink(x) {
                start.get_or_insert(x);
                continue;
            }
            let Some(left_end) = start.take() else {
                continue;
            };
            if x - left_end < min_gap || left_end - first < min_side || last + 1 - x < min_side {
                continue;
            }
            if gutter.replace([left_end, x]).is_some() {
                return Err(Status::UnresolvedColumns);
            }
        }
        Ok(gutter)
    }

    fn segment_print_column(&self, cols: Range<u32>) -> Result<(Review, Vec<Rect>), Invalid> {
        self.segment_print_rect([cols.start, 0, cols.end - cols.start, self.height])
    }

    fn segment_print_rect(
        &self,
        [left, top, width, height]: Rect,
    ) -> Result<(Review, Vec<Rect>), Invalid> {
        let right = left + width;
        let bottom = top + height;
        let mut pixels = Vec::with_capacity((width * height) as usize);
        // Read neighbors from the original page, but never across an area boundary.
        // Column gutters already exceed this radius and contain no supporting ink.
        for y in top..bottom {
            let row = self.row(y);
            pixels.extend((left..right).map(|x| {
                let pixel = row[x as usize];
                if pixel >= FAINT_INK {
                    return pixel;
                }
                let neighbors = x.saturating_sub(2).max(left)..=(x + 2).min(right - 1);
                let supported =
                    (y.saturating_sub(2).max(top)..=(y + 2).min(bottom - 1)).any(|ny| {
                        let row = self.row(ny);
                        neighbors
                            .clone()
                            .any(|nx| (nx != x || ny != y) && row[nx as usize] < FAINT_INK)
                    });
                if supported {
                    pixel
                } else {
                    255
                }
            }));
        }
        Self::clear_faint_blockers(width, height, &mut pixels);
        Crop {
            width,
            height,
            pixels: &pixels,
        }
        .segment_print()
    }

    // A single dark pixel can veto a whole faint line across the page. Only
    // clear it when the same band would otherwise yield a supported proposal.
    fn clear_faint_blockers(width: u32, height: u32, pixels: &mut [u8]) {
        let (mut start, mut dark_count, mut dark) = (0, 0, (0, 0));
        for end in 0..=height {
            let crop = Crop {
                width,
                height,
                pixels,
            };
            if end < height {
                let mut has_ink = false;
                for (x, &p) in crop.row(end).iter().enumerate() {
                    has_ink |= p < FAINT_INK;
                    if p < 128 {
                        dark_count += 1;
                        dark = (x as u32, end);
                    }
                }
                if has_ink {
                    continue;
                }
            }
            if dark_count == 1 && end - start >= 3 {
                let (x, y) = dark;
                let adjacent = (y.saturating_sub(1)..=(y + 1).min(height - 1)).any(|ny| {
                    let row = crop.row(ny);
                    (x.saturating_sub(1)..=(x + 1).min(width - 1))
                        .any(|nx| (nx != x || ny != y) && row[nx as usize] < FAINT_INK)
                });
                // Don't erase a row that would split the band into two weaker
                // fragments. A mark immediately above/below can also block it:
                // the faint pass requires a clear row beside a primary band.
                let splits = y > start
                    && y + 1 < end
                    && !crop.row(y).iter().any(|&p| (128..FAINT_INK).contains(&p));
                if !adjacent
                    && !splits
                    && crop
                        .faint_band(start..end)
                        .is_some_and(|[left, top, w, h]| {
                            y + 1 >= top && y <= top + h && (x + 2 < left || x >= left + w + 2)
                        })
                {
                    pixels[(y * width + x) as usize] = 255;
                }
            }
            start = end + 1;
            dark_count = 0;
        }
    }

    fn faint_gap(&self, gap: Range<u32>, budget: usize, out: &mut Vec<Rect>) -> Result<(), Status> {
        let mut top = gap.start;
        // Split on actual paper rows at the faint threshold. Reject, rather than
        // trim, a band that has no such row between it and a primary band.
        for bottom in gap.clone().chain(std::iter::once(gap.end)) {
            if bottom != gap.end && self.row(bottom).iter().any(|&p| p < FAINT_INK) {
                continue;
            }
            if bottom - top >= 3
                && (top > gap.start || top == 0)
                && (bottom < gap.end || bottom == self.height)
            {
                if let Some(bounds) = self
                    .faint_band(top..bottom)
                    .filter(|&bounds| bounds != [0, 0, self.width, self.height])
                {
                    if out.len() == budget {
                        return Err(Status::LimitReached);
                    }
                    out.push(bounds);
                }
            }
            top = bottom + 1;
        }
        Ok(())
    }

    fn row(&self, y: u32) -> &[u8] {
        let start = (y * self.width) as usize;
        &self.pixels[start..start + self.width as usize]
    }

    fn faint_band(&self, rows: Range<u32>) -> Option<Rect> {
        let (mut left, mut right) = (self.width, 0);
        let (mut top, mut bottom) = (rows.end, rows.start);
        let (mut ink, mut supported_rows) = (0, 0);
        for y in rows.clone() {
            let above = (y > rows.start).then(|| self.row(y - 1));
            let below = (y + 1 < rows.end).then(|| self.row(y + 1));
            let (mut last_end, mut strokes) = (0, 0);
            for (x, &p) in self.row(y).iter().enumerate() {
                if p >= FAINT_INK {
                    continue;
                }
                // Same-column support on an adjacent row discards isolated specks.
                if above.is_some_and(|row| row[x] < FAINT_INK)
                    || below.is_some_and(|row| row[x] < FAINT_INK)
                {
                    // Two clear columns between supported runs count as spacing.
                    if strokes == 0 || x >= last_end + 2 {
                        strokes += 1;
                    }
                    last_end = x + 1;
                    left = left.min(x as u32);
                    right = right.max(last_end as u32);
                    ink += 1;
                }
            }
            if strokes > 0 {
                top = top.min(y);
                bottom = y + 1;
            }
            supported_rows += u32::from(strokes >= 3);
        }
        // A pair of bars or a two-row strip of specks is not enough evidence.
        // Favor horizontal, sparse shapes over seams and solid or shaded regions.
        if supported_rows < 3 {
            return None;
        }
        let (width, height) = (right - left, bottom - top);
        (width > height && 4 * ink <= 3 * width * height).then_some([left, top, width, height])
    }

    fn ink(&self, x: u32, y: u32) -> bool {
        self.pixels[(y * self.width + x) as usize] < 128
    }

    fn scan(&self, layout: Layout, review: &mut Review) -> Result<(), Status> {
        let [ox, oy, w, h] = review.scope;
        if layout == Layout::Mixed {
            return self.bands(review, review.scope, None);
        }
        let rows = interiors(h, |y| (0..w).all(|x| self.ink(x, y)))?;
        let columns = interiors(w, |x| (0..h).all(|y| self.ink(x, y)))?;
        match rows.len() * columns.len() {
            1 => return Err(Status::UnresolvedGrid),
            n if n > LIMIT => return Err(Status::LimitReached),
            _ => (),
        }
        for row in rows {
            for col in &columns {
                let bounds = [
                    ox + col.start,
                    oy + row.start,
                    col.end - col.start,
                    row.end - row.start,
                ];
                let index = review.cells.len();
                review.cells.push(bounds);
                self.bands(review, bounds, Some(index))?;
            }
        }
        Ok(())
    }

    fn bands(
        &self,
        review: &mut Review,
        [x, y, w, h]: Rect,
        cell: Option<usize>,
    ) -> Result<(), Status> {
        let [ox, oy, ..] = review.scope;
        let mut band: Option<Rect> = None;
        for row in y..y + h {
            let mut ink = (x..x + w).filter(|&col| self.ink(col - ox, row - oy));
            if let Some(first) = ink.next() {
                let end = ink.next_back().unwrap_or(first) + 1;
                let [left, top, span, depth] = band.get_or_insert([first, row, 1, 1]);
                let right = (*left + *span).max(end);
                *left = (*left).min(first);
                *span = right - *left;
                *depth = row - *top + 1;
            } else if let Some(bounds) = band.take() {
                review.propose(bounds, cell)?;
            }
        }
        if let Some(bounds) = band {
            review.propose(bounds, cell)?;
        }
        Ok(())
    }
}

/// Extent of at least two primary bands, excluding the sorted faint subset.
fn primary_extent(review: &Review, faint: &[Rect]) -> Option<Range<u32>> {
    let mut faint = faint.iter().peekable();
    let mut primary = 0;
    let (mut start, mut end) = (0, 0);
    for line in &review.lines {
        if faint.peek().copied() == Some(&line.bounds) {
            faint.next();
            continue;
        }
        let [_, top, _, height] = line.bounds;
        if primary == 0 {
            start = top;
        }
        end = top + height;
        primary += 1;
    }
    (primary >= 2).then_some(start..end)
}

/// Maximal non-rule runs between full-span rules, excluding thick borders.
fn interiors(size: u32, rule: impl Fn(u32) -> bool) -> Result<Vec<Range<u32>>, Status> {
    if !rule(0) || !rule(size - 1) {
        return Err(Status::UnresolvedGrid);
    }
    let mut runs = Vec::new();
    let mut start = None;
    for i in 1..size {
        if !rule(i) {
            start.get_or_insert(i);
        } else if let Some(begin) = start.take() {
            if runs.len() == LIMIT {
                return Err(Status::LimitReached);
            }
            runs.push(begin..i);
        }
    }
    if runs.is_empty() {
        Err(Status::UnresolvedGrid)
    } else {
        Ok(runs)
    }
}
