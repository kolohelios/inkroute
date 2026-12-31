//! Offline visual proposals only. No OCR workers, reference input or page template.
#![forbid(unsafe_code)]
#[path = "structure/blocks.rs"]
mod blocks;
#[path = "structure/diagram.rs"]
mod diagram;
#[path = "structure/forms.rs"]
mod forms;
#[path = "structure/mixed.rs"]
mod mixed;
#[path = "structure/rules.rs"]
mod rules;
use inkroute::{
    png::{decode_color_png, Page},
    script::Kind,
    Crop,
};
use serde::Serialize;
use std::{
    io::{self, Read},
    process::ExitCode,
};

type Box4 = [usize; 4];
const MAX: usize = 128;
#[derive(Serialize, Debug)]
struct Region {
    kind: &'static str,
    bounds: Box4,
    style: &'static str,
}
#[derive(Serialize, Debug)]
struct Report {
    version: u8,
    width: usize,
    height: usize,
    review_required: bool,
    truncated: bool,
    regions: Vec<Region>,
}
impl Report {
    fn push(&mut self, kind: &'static str, bounds: Box4) {
        if self.regions.len() >= MAX {
            self.truncated = true;
            return;
        }
        self.regions.push(Region {
            kind,
            bounds,
            style: "unknown",
        });
    }
}
fn detect(page: &Page, rgb: &[u8]) -> Report {
    let (w, h) = (page.width as usize, page.height as usize);
    let mut report = Report {
        version: 1,
        width: w,
        height: h,
        review_required: true,
        truncated: false,
        regions: vec![],
    };
    blocks::find(&mut report, rgb, &page.pixels);
    rules::find(&mut report, &page.pixels);
    // Only the residual analysis mask excludes large visual blocks. The input,
    // including ink that crosses boundaries, stays available for inspection.
    let mut residual = page.pixels.clone();
    for region in &report.regions {
        let [x, y, width, height] = region.bounds;
        for r in y..y + height {
            residual[r * w + x..r * w + x + width].fill(255);
        }
    }
    let mut y = 0;
    let active = |row: usize| {
        residual[row * w..(row + 1) * w]
            .iter()
            .filter(|&&v| v < 144)
            .take(4)
            .count()
            == 4
    };
    while y < h {
        if !active(y) {
            y += 1;
            continue;
        }
        let top = y;
        while y < h && active(y) {
            y += 1;
        }
        if y - top < 6 {
            continue;
        }
        // Split wide gutters before estimating slant. Avoid interpreting a
        // thin connector or scan edge alone as a line of writing.
        let mut start = None;
        let (mut right, mut ink) = (0, 0);
        let height = y - top;
        for x in 0..=w {
            if x < w {
                let n = (top..y).filter(|r| residual[r * w + x] < 144).count();
                if n > 0 {
                    start.get_or_insert(x);
                    right = x + 1;
                    ink += n;
                    continue;
                }
                if x < right + height.max(24) {
                    continue;
                }
            }
            let Some(left) = start.take() else {
                continue;
            };
            let width = right - left;
            let mass = std::mem::take(&mut ink);
            if width < 12 || width < height || mass * 20 < width * height {
                continue;
            }
            report.push("text", [left, top, width, height]);
            if report.truncated {
                return report;
            }
            if height > h / 8 {
                continue;
            }
            let pixels: Vec<_> = (top..y)
                .flat_map(|r| &page.pixels[r * w + left..r * w + right])
                .copied()
                .collect();
            if let (Some(region), Ok(crop)) = (
                report.regions.last_mut(),
                Crop::new(width as u32, height as u32, &pixels),
            ) {
                region.style = match crop.classify_script().kind {
                    Kind::Print => "print",
                    Kind::CursiveLine => "cursive",
                    Kind::Unknown => "unknown",
                };
            }
        }
    }
    report
}
fn run() -> Option<()> {
    let mut args = std::env::args_os().skip(1);
    let mode = match args.next() {
        None => "structure",
        Some(flag) if flag == "--connections" && args.next().is_none() => "connections",
        Some(flag) if flag == "--fields" && args.next().is_none() => "fields",
        Some(flag) if flag == "--mixed" && args.next().is_none() => "mixed",
        _ => return None,
    };
    let mut bytes = Vec::new();
    io::stdin()
        .take(8 * 1024 * 1024 + 1)
        .read_to_end(&mut bytes)
        .ok()?;
    let (page, rgb) = decode_color_png(&bytes).ok()?;
    let report = detect(&page, &rgb);
    let json = match mode {
        "connections" => serde_json::to_string(&diagram::propose(&report, &page.pixels)),
        "fields" => serde_json::to_string(&forms::propose(&report, &page.pixels, &rgb)),
        "mixed" => serde_json::to_string(&mixed::plan(&report, &page.pixels, &rgb)),
        _ => serde_json::to_string(&report),
    };
    println!("{}", json.ok()?);
    Some(())
}
fn main() -> ExitCode {
    if run().is_some() {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(2)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn report(width: u32, height: u32, paint: impl Fn(usize, usize) -> [u8; 3]) -> Report {
        let mut rgb = Vec::new();
        let mut pixels = Vec::new();
        for y in 0..height as usize {
            for x in 0..width as usize {
                let color = paint(x, y);
                rgb.extend_from_slice(&color);
                pixels.push(color[1]);
            }
        }
        detect(
            &Page {
                width,
                height,
                pixels,
            },
            &rgb,
        )
    }

    #[test]
    fn paper_and_tiny_inputs_are_not_nodes() {
        for (w, h) in [(1, 1), (1, 100), (32, 2), (100, 100), (240, 360)] {
            assert!(report(w, h, |_, _| [245, 230, 184]).regions.is_empty());
        }
    }

    #[test]
    fn connected_fills_and_separate_ruling() {
        let result = report(400, 320, |x, y| {
            if (40..112).contains(&y) && ((20..120).contains(&x) || (200..300).contains(&x))
                || (74..77).contains(&y) && (120..200).contains(&x)
            {
                [180, 214, 225]
            } else if (40..360).contains(&x) && [160, 192, 224, 256].contains(&y) {
                [130; 3]
            } else {
                [255; 3]
            }
        });
        let kinds: Vec<_> = result.regions.iter().map(|r| r.kind).collect();
        assert_eq!(kinds, ["shape", "shape", "ruled"]);
        assert!(!result.truncated);
    }

    #[test]
    fn overflow_is_visible() {
        let result = report(100, 1800, |x, y| {
            if y % 12 < 7 && (10..80).contains(&x) {
                [30; 3]
            } else {
                [255; 3]
            }
        });
        assert_eq!(result.regions.len(), MAX);
        assert!(result.truncated && result.review_required);
    }
}
