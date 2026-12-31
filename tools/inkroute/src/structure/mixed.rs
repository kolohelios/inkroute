//! One pixel source, independent plain bands and nested recognition targets.
use super::{diagram, forms, pixel_count, Box4, Report};
use serde::Serialize;

#[derive(Serialize)]
pub struct Plan<'a> {
    pub version: u8,
    pub structure: &'a Report,
    pub diagram: diagram::Diagram,
    pub forms: forms::Forms,
    pub bands: Vec<Box4>,
    pub bodies: Vec<(usize, Box4)>,
    pub targets: Vec<Target>,
}

#[derive(Serialize)]
pub struct Target {
    pub role: &'static str,
    /// One-based structure ID for text/nodes, field ID for labels/values.
    pub source: usize,
    pub bounds: Box4,
    pub route: &'static str,
}

/// Partition the page into full-width bands independent of detected fields.
/// Cuts favor quiet rows without losing or duplicating source scanlines.
///
/// Supply tightly packed, row-major grayscale with nonzero dimensions and at
/// most 4,194,304 pixels. Invalid dimensions or buffer length yield no bands.
pub fn bands(gray: &[u8], width: usize, height: usize) -> Vec<Box4> {
    if pixel_count(width, height) != Some(gray.len()) {
        return Vec::new();
    }
    let mut result = vec![];
    let mut y = 0;
    while height - y > 640 {
        let cut = (y + 400..=y + 600)
            .min_by_key(|&r| {
                let ink = gray[(r - 2) * width..(r + 2) * width]
                    .iter()
                    .filter(|&&v| v < 175)
                    .count();
                (ink, r.abs_diff(y + 500))
            })
            .unwrap_or(y + 500);
        result.push([0, y, width, cut - y]);
        y = cut;
    }
    result.push([0, y, width, height - y]);
    // Long quiet gutters can separate text rows that Vision otherwise
    // traverses column-first. Keep the coarse partition on crowded pages.
    let mut split = vec![];
    for &[_, top, _, h] in &result {
        let mut start = top;
        let mut last = None;
        for r in top..top + h {
            if gray[r * width..(r + 1) * width]
                .iter()
                .filter(|&&v| v < 175)
                .take(6)
                .count()
                < 6
            {
                continue;
            }
            if let Some(previous) = last {
                let cut = (previous + r) / 2;
                if r - previous >= 25 && cut >= start + 48 && cut + 48 <= top + h {
                    split.push([0, start, width, cut - start]);
                    start = cut;
                }
            }
            last = Some(r);
        }
        split.push([0, start, width, top + h - start]);
    }
    if split.len() <= 25 {
        split
    } else {
        result
    }
}

// A second crop hypothesis when the lower inscription differs in color.
// Keep the full shape: a hue change need not be a caption boundary.
fn body(gray: &[u8], rgb: &[u8], width: usize, [x, y, w, h]: Box4) -> Option<Box4> {
    if h < 48 || w < 48 {
        return None;
    }
    let mut tones = [0usize; 256];
    let mut hues = [0usize; 511];
    let hue = |i: usize| usize::from(rgb[3 * i + 2]) + 255 - usize::from(rgb[3 * i + 1]);
    for r in y..y + h {
        for i in r * width + x..r * width + x + w {
            tones[usize::from(gray[i])] += 1;
            hues[hue(i)] += 1;
        }
    }
    let median = |counts: &[usize]| {
        let mut n = 0;
        counts
            .iter()
            .position(|&count| {
                n += count;
                n * 2 >= w * h
            })
            .unwrap_or(0)
    };
    let (paper, blue) = (median(&tones), median(&hues));
    let mut rows = vec![(0usize, 0usize); h];
    for (j, (cool, other)) in rows.iter_mut().enumerate() {
        let start = (y + j) * width + x + w / 10;
        for (i, &tone) in gray[start..start + w - 2 * (w / 10)].iter().enumerate() {
            if usize::from(tone) + 30 < paper {
                if hue(start + i) > blue + 6 {
                    *cool += 1;
                } else {
                    *other += 1;
                }
            }
        }
    }
    if rows[..3 * h / 5].iter().map(|r| r.0).sum::<usize>() < w / 2 {
        return None;
    }
    let cut = (3 * h / 5..h - h / 18).find(|&j| {
        let (a, b) = rows[j..(j + h / 16).min(h)]
            .iter()
            .fold((0, 0), |(a, b), &(u, v)| (a + u, b + v));
        b > w / 2 && b > a * 3
    })?;
    let left = x.saturating_sub(w / 9);
    let top = y.saturating_sub(h / 18);
    Some([
        left,
        top,
        (x + w + w / 9).min(width) - left,
        y + cut + h / 24 - top,
    ])
}

fn covered([x, y, w, h]: Box4, [u, v, a, b]: Box4) -> bool {
    let width = (x + w).min(u + a).saturating_sub(x.max(u));
    let height = (y + h).min(v + b).saturating_sub(y.max(v));
    2 * width * height >= w * h
}

fn line_route([_, _, w, h]: Box4) -> &'static str {
    if w >= h && w + 24 <= (h + 24) * 16 {
        "compare_line"
    } else {
        "vision"
    }
}

/// Propose bands and recognition targets without executing workers.
///
/// Use a report from [`super::detect`] and its original row-major grayscale
/// and RGB buffers. Invalid dimensions, buffer lengths, region count or bounds
/// leave the source report intact and yield no derived proposals.
pub fn plan<'a>(report: &'a Report, gray: &[u8], rgb: &[u8]) -> Plan<'a> {
    if !report.valid_for(gray) || rgb.len() != 3 * gray.len() {
        return Plan {
            version: 1,
            structure: report,
            diagram: diagram::Diagram::empty(report),
            forms: forms::Forms::empty(report),
            bands: vec![],
            bodies: vec![],
            targets: vec![],
        };
    }
    let diagram = diagram::propose(report, gray);
    let forms = forms::propose(report, gray, rgb);
    let mut targets = vec![];
    let mut bodies = vec![];
    for node in &diagram.nodes {
        if node.ink == "marked" && report.regions[node.id - 1].style != "framed_interior" {
            if let Some(rect) = body(gray, rgb, report.width, node.bounds) {
                bodies.push((node.id, rect));
            }
        }
        targets.push(Target {
            role: "node",
            source: node.id,
            bounds: node.bounds,
            route: if node.ink == "no_mark_detected" {
                "skip"
            } else {
                "vision"
            },
        });
    }
    for (i, f) in forms.fields.iter().enumerate() {
        if let Some(bounds) = f.label {
            targets.push(Target {
                role: "label",
                source: i + 1,
                bounds,
                route: "vision",
            });
        }
        if let Some(bounds) = f.value {
            let mask = f.status == "obscured";
            targets.push(Target {
                role: if mask { "mask" } else { "value" },
                source: i + 1,
                bounds,
                route: if mask {
                    "skip"
                } else if f.label.is_some() {
                    line_route(bounds)
                } else {
                    "vision"
                },
            });
        }
    }
    for (i, r) in report.regions.iter().enumerate() {
        if r.kind != "text" {
            continue;
        }
        let duplicate = targets
            .iter()
            .any(|t| matches!(t.role, "label" | "value" | "mask") && covered(r.bounds, t.bounds));
        let route = if duplicate {
            "skip"
        } else if r.style == "cursive" {
            line_route(r.bounds)
        } else {
            "vision"
        };
        targets.push(Target {
            role: "text",
            source: i + 1,
            bounds: r.bounds,
            route,
        });
    }
    Plan {
        version: 1,
        structure: report,
        diagram,
        forms,
        bands: bands(gray, report.width, report.height),
        bodies,
        targets,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bands_tessellate_and_avoid_writing() {
        let mut page = vec![255; 1600 * 40];
        page[485 * 40..520 * 40].fill(0);
        let rows = bands(&page, 40, 1600);
        assert_eq!(rows[0][3], 483);
        let mut at = 0;
        for [x, y, w, h] in rows {
            assert_eq!([x, y, w], [0, at, 40]);
            at += h;
        }
        assert_eq!(at, 1600);
    }
    #[test]
    fn second_crop_requires_a_distinct_lower_band() {
        let mut gray = vec![200; 100 * 100];
        let mut rgb = vec![200; 3 * 100 * 100];
        for y in [25, 26, 77, 78] {
            for x in 25..75 {
                let i = 100 * y + x;
                gray[i] = 70;
                rgb[3 * i..3 * i + 3].copy_from_slice(&[55, 55, 130]);
            }
        }
        assert_eq!(body(&gray, &rgb, 100, [0, 0, 100, 100]), None);
        rgb[3 * 7000..].fill(70);
        let rect = body(&gray, &rgb, 100, [0, 0, 100, 100]).unwrap();
        assert!(rect[3] > 26 && rect[3] < 80);
        assert_eq!(rect[2], 100);
    }
    #[test]
    fn line_and_overlap_guards() {
        assert_eq!(line_route([0, 0, 20, 60]), "vision");
        assert_eq!(line_route([0, 0, 800, 12]), "vision");
        assert_eq!(line_route([0, 0, 240, 60]), "compare_line");
        assert!(covered([5, 6, 80, 30], [0, 0, 100, 50]));
        assert!(!covered([5, 6, 80, 30], [0, 0, 10, 50]));
    }
}
