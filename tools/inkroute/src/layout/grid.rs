//! One continuous, axis-aligned ruled grid, not general table inference.
use super::{Crop, Invalid, Line, PrintPage, Rect, Status, FAINT_INK, LIMIT};

#[derive(Debug, PartialEq, Eq, serde::Serialize)]
pub struct Grid {
    /// Half-open rule intervals, not the interiors between them.
    pub horizontal: Vec<[u32; 2]>,
    pub vertical: Vec<[u32; 2]>,
}

fn add_rule(rules: &mut Vec<[u32; 2]>, position: u32, limit: usize) -> Result<(), Status> {
    if let Some([_, end]) = rules.last_mut() {
        if *end == position {
            *end += 1;
            return Ok(());
        }
    }
    if rules.len() == limit {
        return Err(Status::LimitReached);
    }
    rules.push([position, position + 1]);
    Ok(())
}

impl Crop<'_> {
    pub(super) fn print_grid(&self) -> Result<Option<Grid>, Status> {
        if self.width < 5 || self.height < 5 {
            return Ok(None);
        }
        let mut horizontal = Vec::new();
        let mut edges: Option<[u32; 2]> = None;
        let mut inconsistent = false;
        for y in 0..self.height {
            let mut start = 0;
            for (x, &pixel) in self.row(y).iter().chain([&255]).enumerate() {
                if pixel < FAINT_INK {
                    continue;
                }
                let end = x as u32;
                if end - start >= self.width.div_ceil(2) {
                    let [left, right] = *edges.get_or_insert([start, end]);
                    inconsistent |= left.abs_diff(start) > 1 || right.abs_diff(end) > 1;
                    add_rule(&mut horizontal, y, LIMIT + 1)?;
                    break;
                }
                start = end + 1;
            }
        }
        let Some([left, right]) = edges.filter(|_| horizontal.len() >= 2) else {
            return Ok(None);
        };

        // Count vertical support only between horizontal rules. Intersections
        // alone must not turn every column of a tightly ruled page into ink.
        let top = horizontal[0][0];
        let bottom = horizontal[horizontal.len() - 1][1];
        let mut vertical = Vec::new();
        let mut broken = false;
        for x in left.saturating_sub(1)..(right + 1).min(self.width) {
            let mut solid = true;
            let mut partial = false;
            for pair in horizontal.windows(2) {
                let rows = pair[0][1]..pair[1][0];
                let depth = rows.len();
                let ink = rows
                    .filter(|&y| self.row(y)[x as usize] < FAINT_INK)
                    .count();
                solid &= ink == depth;
                partial |= ink * 4 >= depth * 3;
            }
            if solid && (top + 1..bottom - 1).all(|y| self.row(y)[x as usize] < FAINT_INK) {
                add_rule(&mut vertical, x, 17)?;
            } else if partial {
                broken = true;
            }
        }
        if vertical.len() < 2 || (horizontal.len() == 2 && vertical.len() == 2) {
            return Ok(None); // Repeated underlines without two sides.
        }
        let end = vertical[vertical.len() - 1][1];
        let start = vertical[0][0];
        if horizontal.len() < 3
            || vertical.len() < 3
            || inconsistent
            || broken
            || vertical[0][0].abs_diff(left) > 1
            || end.abs_diff(right) > 1
            || (end - start) * 2 < self.width
            || horizontal.iter().any(|&[a, b]| {
                (a..b).any(|y| {
                    self.row(y)[start as usize + 1..end as usize - 1]
                        .iter()
                        .any(|&p| p >= FAINT_INK)
                })
            })
        {
            return Err(Status::UnresolvedGrid);
        }
        // A short break across an entire horizontal rule can hide a row.
        // Check interior spans, excluding the vertical strokes themselves.
        for pair in horizontal.windows(2) {
            for y in pair[0][1]..pair[1][0] {
                let row = self.row(y);
                // Don't silently assign a marginal note to a cell or drop it.
                if row[..start.saturating_sub(1) as usize]
                    .iter()
                    .chain(&row[(end + 1).min(self.width) as usize..])
                    .any(|&p| p < FAINT_INK)
                    || vertical.windows(2).any(|v| {
                        let span = &row[v[0][1] as usize..v[1][0] as usize];
                        span.iter().filter(|&&p| p < FAINT_INK).count() * 4 >= span.len() * 3
                    })
                {
                    return Err(Status::UnresolvedGrid);
                }
            }
        }
        if (horizontal.len() - 1) * (vertical.len() - 1) > LIMIT {
            return Err(Status::LimitReached);
        }
        Ok(Some(Grid {
            horizontal,
            vertical,
        }))
    }

    // Only split the final primary band above the grid, and only if each
    // column has a separate ink span. A spanning title remains a single line.
    fn split_header(&self, [x, y, w, h]: Rect, grid: &Grid) -> Option<Vec<Line>> {
        let mut headers = Vec::new();
        let mut last = None;
        for pair in grid.vertical.windows(2) {
            let mut span = (pair[0][1]..pair[1][0])
                .filter(|&col| x <= col && col < x + w && (y..y + h).any(|row| self.ink(col, row)));
            let left = span.next()?;
            let right = span.next_back().unwrap_or(left) + 1;
            if last.map_or(x != left, |end| left < end + 24) {
                return None;
            }
            if let Some(end) = last {
                if (y..y + h).any(|row| {
                    self.row(row)[end as usize..left as usize]
                        .iter()
                        .any(|&p| p < FAINT_INK)
                }) {
                    return None;
                }
            }
            headers.push(Line {
                bounds: [left, y, right - left, h],
                cell: None,
            });
            last = Some(right);
        }
        (last == Some(x + w)).then_some(headers)
    }

    pub(super) fn segment_print_grid(&self, scope: Rect, grid: Grid) -> Result<PrintPage, Invalid> {
        let mut page = PrintPage::empty(scope, Status::Scanned);
        let top = grid.horizontal[0][0];
        let bottom = grid.horizontal[grid.horizontal.len() - 1][1];
        for rows in grid.horizontal.windows(2) {
            for cols in grid.vertical.windows(2) {
                page.review.cells.push([
                    cols[0][1],
                    rows[0][1],
                    cols[1][0] - cols[0][1],
                    rows[1][0] - rows[0][1],
                ]);
            }
        }
        let regions = std::iter::once((None, [0, 0, self.width, top]))
            .chain(
                page.review
                    .cells
                    .iter()
                    .enumerate()
                    .map(|(i, &rect)| (Some(i), rect)),
            )
            .chain(std::iter::once((
                None,
                [0, bottom, self.width, self.height - bottom],
            )));
        for (cell, rect @ [x, y, _, h]) in regions {
            if h == 0 {
                continue;
            }
            let (local, faint) = self.segment_print_rect(rect)?;
            if local.status != Status::Scanned {
                return Ok(PrintPage::empty(scope, local.status));
            }
            if local.lines.len() + page.review.lines.len() > LIMIT {
                return Ok(PrintPage::empty(scope, Status::LimitReached));
            }
            let translate = |[a, b, w, h]: Rect| [a + x, b + y, w, h];
            let count = local.lines.len();
            let mut previous_primary = false;
            for (i, mut line) in local.lines.into_iter().enumerate() {
                let primary = !faint.contains(&line.bounds);
                line.cell = cell;
                line.bounds = translate(line.bounds);
                if cell.is_none() && y == 0 && i + 1 == count && primary {
                    if let Some(headers) = self.split_header(line.bounds, &grid) {
                        if page.review.lines.len() + headers.len() > LIMIT {
                            return Ok(PrintPage::empty(scope, Status::LimitReached));
                        }
                        page.review.lines.extend(headers);
                        continue;
                    }
                }
                if let Some(previous) = page.review.lines.last_mut() {
                    // A small detached descender can be a second primary band.
                    let [a, b, w, height] = previous.bounds;
                    let [u, v, width, h] = line.bounds;
                    if cell.is_some()
                        && previous.cell == cell
                        && primary
                        && previous_primary
                        && v == b + height + 1
                        && h * 6 <= height
                        && width * 4 <= w
                        && a <= u
                        && u + width <= a + w
                    {
                        previous.bounds[3] += 1 + h;
                        previous_primary = false;
                        continue;
                    }
                }
                previous_primary = primary;
                page.review.lines.push(line);
            }
            page.faint.extend(faint.into_iter().map(translate));
        }
        page.grid = Some(grid);
        Ok(page)
    }
}
