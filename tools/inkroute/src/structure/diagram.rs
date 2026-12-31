//! Downward, page-local visual hypotheses. Never use label text or identities.
use super::{Box4, Report, MAX};
use serde::Serialize;

#[derive(Serialize)]
pub struct Diagram {
    pub version: u8,
    pub width: usize,
    pub height: usize,
    pub review_required: bool,
    pub truncated: bool,
    pub nodes: Vec<Node>,
    pub links: Vec<Link>,
    pub unresolved: Vec<usize>,
}
#[derive(Serialize)]
pub struct Node {
    pub id: usize,
    pub bounds: Box4,
    pub ink: &'static str,
}
#[derive(Serialize)]
pub struct Link {
    pub upper: usize,
    pub lower: usize,
    pub path: Vec<[usize; 2]>,
    pub continuation: &'static str,
}

impl Diagram {
    pub(super) fn empty(report: &Report) -> Self {
        Self {
            version: 1,
            width: report.width,
            height: report.height,
            review_required: true,
            truncated: report.truncated,
            nodes: vec![],
            links: vec![],
            unresolved: vec![],
        }
    }
}

// Inspect the interior only. Printed labels and decorations can also be dark;
// absence here says nothing about the rest of the fill.
fn ink(pixels: &[u8], width: usize, [x, y, w, h]: Box4) -> &'static str {
    let mut hist = [0usize; 256];
    let mut n = 0;
    for row in y + h / 6..y + 3 * h / 4 {
        for &v in &pixels[row * width + x + w / 6..row * width + x + 5 * w / 6] {
            hist[v as usize] += 1;
            n += 1;
        }
    }
    let mut count = 0;
    let median = hist
        .iter()
        .position(|c| {
            count += c;
            count * 2 >= n
        })
        .unwrap_or(0);
    let dark = hist[..median.saturating_sub(32)].iter().sum::<usize>();
    if dark * 200 >= n {
        "marked"
    } else if dark == 0 && median >= 96 {
        "no_mark_detected"
    } else {
        "uncertain"
    }
}

fn levels(nodes: &[Node]) -> Vec<Vec<&Node>> {
    let mut order: Vec<_> = nodes.iter().collect();
    order.sort_by_key(|n| n.bounds[1]);
    let mut rows: Vec<Vec<&Node>> = vec![];
    let mut bottom = 0;
    for node in order {
        let [_, y, _, h] = node.bounds;
        if y >= bottom {
            rows.push(vec![]);
        }
        bottom = bottom.max(y + h);
        if let Some(row) = rows.last_mut() {
            row.push(node);
        }
    }
    rows
}

fn ridge(row: &[u8], x: usize) -> bool {
    // A neighboring converging stroke can occupy one of the wide flanks.
    let flank = |offset: usize| row[x - offset].min(row[x + offset]);
    row[x].saturating_add(8) < flank(16).max(flank(10))
}

// Candidate centers of narrow dark strokes against the immediate surroundings.
fn ridges(row: &[u8]) -> Vec<usize> {
    let mut peaks = vec![];
    let mut start = None;
    for x in 16..row.len().saturating_sub(16) {
        if ridge(row, x) {
            start.get_or_insert(x);
        } else if let Some(left) = start.take() {
            if (2..=28).contains(&(x - left)) {
                peaks.push((x + left) / 2);
            }
        }
    }
    peaks
}

// Follow a ridge through the open corridor, not through ornate node borders.
// A short interruption can be bridged, but only observed positions are returned.
fn traces(pixels: &[u8], width: usize, a: usize, b: usize) -> Option<Vec<Vec<[usize; 2]>>> {
    let margin = (b - a) / 6;
    let (top, end) = (a + margin, b - margin);
    let mut paths: Vec<Vec<[usize; 2]>> = vec![];
    for y in (top..end).step_by(2) {
        let points = ridges(&pixels[y * width..(y + 1) * width]);
        if y == top {
            if points.len() > MAX {
                return None;
            }
            paths = points.into_iter().map(|x| vec![[x, y]]).collect();
            continue;
        }
        paths.retain_mut(|path| {
            let [x, last] = path[path.len() - 1];
            let dy = y - last;
            if dy > 12 {
                return false;
            }
            let i = points.partition_point(|&u| u < x);
            if let Some(&u) = points[i.saturating_sub(1)..(i + 1).min(points.len())]
                .iter()
                .min_by_key(|u| u.abs_diff(x))
            {
                if u.abs_diff(x) <= dy * 2 + 2 {
                    path.push([u, y]);
                }
            }
            true
        });
    }
    paths.retain(|p| p.len() * 10 >= (end - top) * 4 && p.last().is_some_and(|v| end - v[1] <= 6));
    Some(paths)
}

fn attach<'a>(row: &[&'a Node], x: usize, slack: usize) -> Option<&'a Node> {
    let mut near = row.iter().filter(|n| {
        let [left, _, w, _] = n.bounds;
        x + slack >= left && x < left + w + slack
    });
    let node = *near.next()?;
    near.next().is_none().then_some(node)
}

// Estimate where the observed stroke meets each row, using the closest
// quarter of the path. Do not extend the displayed evidence into either box.
fn project([x, y]: [usize; 2], [u, v]: [usize; 2], row: usize) -> Option<usize> {
    let dx = u as i64 - x as i64;
    let value = x as i64 + dx * (row as i64 - y as i64) / (v as i64 - y as i64);
    usize::try_from(value).ok()
}

// Require continuation near each row, not just a floating dash pointing at it.
// This checks nearby ink, not contact with a specific outline.
fn support(pixels: &[u8], width: usize, [mut x, start]: [usize; 2], edge: usize) -> Option<bool> {
    let distance = start.abs_diff(edge);
    let mut hits = 0;
    let mut last = 0;
    for step in 1..distance {
        let y = if start < edge {
            start + step
        } else {
            start - step
        };
        let row = &pixels[y * width..(y + 1) * width];
        let radius = 2 * (step - last) + 2;
        let left = x.saturating_sub(radius).max(16);
        let right = (x + radius + 1).min(width.saturating_sub(16));
        if let Some(u) = (left..right)
            .filter(|&u| ridge(row, u))
            .min_by_key(|v| v.abs_diff(x))
        {
            hits += 1;
            last = step;
            x = u;
        } else if step - last > 5 {
            break;
        }
    }
    // A short extension is a diagnostic, not a resolved connection.
    (hits * 3 >= distance).then_some(hits * 2 >= distance && last * 3 >= distance * 2)
}

fn corridor(graph: &mut Diagram, pixels: &[u8], upper: &[&Node], lower: &[&Node]) {
    let a = upper
        .iter()
        .map(|n| n.bounds[1] + n.bounds[3])
        .max()
        .unwrap_or(0);
    let b = lower[0].bounds[1];
    let mut candidates = vec![];
    if b >= a + 36 {
        if let Some(paths) = traces(pixels, graph.width, a, b) {
            for path in paths {
                let end = path.len() - 1;
                let k = path.len() / 4;
                let Some(first) = project(path[0], path[k], a) else {
                    continue;
                };
                let Some(last) = project(path[end], path[end - k], b) else {
                    continue;
                };
                let Some(source) = attach(upper, first, (b - a) / 4) else {
                    continue;
                };
                let Some(target) = attach(lower, last, 0) else {
                    continue;
                };
                let [x, _, w, _] = target.bounds;
                // A cut-off shape may belong to another page. Never close the gap by guessing.
                if x < 12 || x + w + 12 > graph.width || !(x..x + w).contains(&path[end][0]) {
                    continue;
                }
                let (Some(up), Some(down)) = (
                    support(pixels, graph.width, path[0], a),
                    support(pixels, graph.width, path[end], b),
                ) else {
                    continue;
                };
                candidates.push(Link {
                    continuation: if up && down { "supported" } else { "partial" },
                    upper: source.id,
                    lower: target.id,
                    path,
                });
            }
        } else {
            graph.truncated = true;
        }
    }
    for source in upper {
        let mut matches = candidates.iter().filter(|l| l.upper == source.id);
        if let Some(link) = matches.next() {
            if matches.next().is_none()
                && !candidates
                    .iter()
                    .any(|other| other.upper != link.upper && intersect(link, other))
            {
                let stride = link.path.len().div_ceil(96);
                let mut path: Vec<_> = link.path.iter().step_by(stride).copied().collect();
                if path.last() != link.path.last() {
                    path.push(link.path[link.path.len() - 1]);
                }
                graph.links.push(Link {
                    continuation: link.continuation,
                    upper: link.upper,
                    lower: link.lower,
                    path,
                });
                continue;
            }
        }
        graph.unresolved.push(source.id);
    }
}

fn intersect(a: &Link, b: &Link) -> bool {
    let mut j = 0;
    let order = a.path[0][0] < b.path[0][0];
    for &[x, y] in &a.path {
        while j < b.path.len() && b.path[j][1] < y {
            j += 1;
        }
        if let Some(&[u, v]) = b.path.get(j) {
            if v == y && (x.abs_diff(u) < 4 || (x < u) != order) {
                return true;
            }
        }
    }
    false
}

/// Propose nodes and possible connections from the report's grayscale page.
///
/// Use a report from [`super::detect`] and its original row-major grayscale
/// pixels. Invalid dimensions, buffer length, region count or bounds yield no
/// proposals.
pub fn propose(report: &Report, pixels: &[u8]) -> Diagram {
    let mut graph = Diagram::empty(report);
    if !report.valid_for(pixels) {
        return graph;
    }
    let nodes: Vec<_> = report
        .regions
        .iter()
        .enumerate()
        .filter(|(_, r)| r.kind == "shape")
        .map(|(i, r)| Node {
            id: i + 1,
            bounds: r.bounds,
            ink: ink(pixels, report.width, r.bounds),
        })
        .collect();
    let rows = levels(&nodes);
    for pair in rows.windows(2) {
        if report.truncated
            || pair
                .iter()
                .flat_map(|level| level.iter())
                .any(|node| report.regions[node.id - 1].style == "framed_interior")
        {
            // An omitted node could provide a competing destination. An interior
            // crop is not a border: the ridge tracer can follow the rim itself.
            // Retain these levels as blockers rather than linking across them.
            graph.unresolved.extend(pair[0].iter().map(|n| n.id));
        } else {
            corridor(&mut graph, pixels, &pair[0], &pair[1]);
        }
    }
    graph.nodes = nodes;
    graph
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn continuation_is_graded_and_does_not_assert_contact() {
        let mut gray = vec![250; 100 * 100];
        assert_eq!(support(&gray, 100, [50, 40], 10), None);
        for y in 28..40 {
            gray[y * 100 + 50] = 20;
        }
        assert_eq!(support(&gray, 100, [50, 40], 10), Some(false));
        for y in 11..28 {
            gray[y * 100 + 50] = 20;
        }
        assert_eq!(support(&gray, 100, [50, 40], 10), Some(true));
    }

    #[test]
    fn unresolved_when_multiple_sources_overlap_or_region_list_is_incomplete() {
        let mut report = Report {
            version: 1,
            width: 240,
            height: 240,
            review_required: true,
            truncated: false,
            regions: vec![],
        };
        let mut gray = vec![250; 240 * 240];
        for y in 40..190 {
            gray[y * 240 + 98..y * 240 + 102].fill(50);
        }
        report.push("shape", [60, 10, 80, 50]);
        report.push("shape", [60, 170, 80, 50]);
        assert_eq!(propose(&report, &gray).links.len(), 1);
        report.truncated = true;
        assert_eq!(propose(&report, &gray).unresolved, [1]);
        report.truncated = false;
        report.push("shape", [80, 10, 80, 50]);
        let r = propose(&report, &gray);
        assert!(r.links.is_empty());
        assert_eq!(r.unresolved, [1, 3]);
    }
}
