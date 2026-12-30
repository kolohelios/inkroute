//! Evaluation driver and private layout helper for the opt-in draft package.
use inkroute::deskew::source_bounds;
use inkroute::layout::{Layout, Rect};
use inkroute::paragraphs::{group_lines, DraftLine};
use inkroute::Crop;
use serde_json::json;
use std::io::{self, Read, Write};
use std::path::Path;
use std::sync::atomic::AtomicBool;
use std::time::{Duration, Instant};

fn read_input(limit: u64) -> io::Result<Vec<u8>> {
    let mut bytes = Vec::new();
    io::stdin().take(limit + 1).read_to_end(&mut bytes)?;
    if bytes.len() > limit as usize {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "oversized input",
        ));
    }
    Ok(bytes)
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let first = args.next().ok_or("missing width")?;
    #[cfg(feature = "draft-png")]
    if first == "--decode-png-v1" && args.next().is_none() {
        let bytes = read_input(8 * 1024 * 1024)?;
        let mut out = io::stdout().lock();
        match inkroute::png::decode_png(&bytes) {
            Ok(page) => {
                out.write_all(b"PNG1")?;
                out.write_all(&page.width.to_be_bytes())?;
                out.write_all(&page.height.to_be_bytes())?;
                out.write_all(&page.pixels)?;
            }
            Err(_) => out.write_all(b"invalid_image")?,
        }
        out.flush()?;
        return Ok(());
    }
    if first == "--script-slant-v2" && args.next().is_none() {
        // Each unpadded grayscale line has a big-endian width and height.
        const MAX_LINES: usize = 32;
        const MAX_PIXELS: usize = 4 * 1024 * 1024;
        let bytes = read_input((MAX_PIXELS + 8 * MAX_LINES) as u64)?;
        let mut frames = bytes.as_slice();
        let mut remaining = MAX_PIXELS;
        let mut labels = Vec::new();
        while !frames.is_empty() {
            if labels.len() == MAX_LINES {
                return Err("too many lines".into());
            }
            let (w, rest) = frames.split_first_chunk().ok_or("missing width")?;
            let (h, rest) = rest.split_first_chunk().ok_or("missing height")?;
            let (width, height) = (u32::from_be_bytes(*w), u32::from_be_bytes(*h));
            let size = u64::from(width) * u64::from(height);
            if size == 0 || size > remaining as u64 || size > rest.len() as u64 {
                return Err("invalid line frame".into());
            }
            let (pixels, next) = rest.split_at(size as usize);
            let crop = Crop::new(width, height, pixels).map_err(|_| "invalid line")?;
            labels.push(crop.classify_script());
            remaining -= pixels.len();
            frames = next;
        }
        println!("{}", serde_json::to_string(&labels)?);
        return Ok(());
    }
    if first == "--source-bounds-v1" && args.next().is_none() {
        #[derive(serde::Deserialize)]
        #[serde(deny_unknown_fields)]
        struct Request {
            width: u32,
            height: u32,
            slope: i32,
            boxes: Vec<Rect>,
        }
        let request: Request = serde_json::from_slice(&read_input(32 * 1024)?)?;
        if request.boxes.len() > 512 {
            return Err("too many source boxes".into());
        }
        let boxes = request
            .boxes
            .into_iter()
            .map(|rect| {
                source_bounds(rect, request.width, request.height, request.slope)
                    .ok_or("invalid source box")
            })
            .collect::<Result<Vec<_>, _>>()?;
        println!("{}", serde_json::to_string(&boxes)?);
        return Ok(());
    }
    if first == "--paragraphs-v1" && args.next().is_none() {
        // No raster, worker configuration or alternative readings enter this pass.
        #[derive(serde::Deserialize)]
        #[serde(deny_unknown_fields)]
        struct Draft {
            lines: Vec<DraftLine>,
            grid_top: Option<u32>,
        }
        let draft: Draft = serde_json::from_slice(&read_input(4 * 1024 * 1024)?)?;
        let groups =
            group_lines(&draft.lines, draft.grid_top).map_err(|_| "invalid draft lines")?;
        println!("{}", serde_json::to_string(&groups)?);
        return Ok(());
    }
    let width = first.parse()?;
    let height = args.next().ok_or("missing height")?.parse()?;
    let bytes = read_input(4 * 1024 * 1024)?;
    let crop = Crop::new(width, height, &bytes).map_err(|_| "invalid crop")?;
    let result = match (args.next(), args.next()) {
        (None, None) => {
            let review = crop
                .segment([width, height], [0, 0, 10000, 10000], Layout::Mixed, &[])
                .map_err(|_| "invalid scope")?;
            let lines: Vec<_> = review.lines().iter().map(|line| line.bounds).collect();
            let uncovered: Vec<_> = review.uncovered().collect();
            json!({"status": format!("{:?}", review.status), "lines": lines, "uncovered": uncovered})
        }
        (Some(mode), None) if mode == "--deskew-v1" => {
            let page = crop.deskew().map_err(|_| "invalid deskew input")?;
            let header = json!({"slope": page.slope, "reason": page.reason});
            let mut out = io::stdout().lock();
            writeln!(out, "{header}")?;
            if page.slope != 0 {
                out.write_all(&page.pixels)?;
            }
            return Ok(());
        }
        (Some(mode), None) if mode == "--draft-print-v6" => {
            let page = crop.segment_print_page().map_err(|_| "invalid scope")?;
            let review = page.review;
            let lines: Vec<_> = review.lines().iter().map(|line| line.bounds).collect();
            let uncovered: Vec<_> = review.uncovered().take(4097).collect();
            let grid = page
                .grid
                .map(|g| json!({"horizontal": g.horizontal, "vertical": g.vertical}));
            if uncovered.len() > 4096 {
                json!({"status": "LimitReached", "lines": [], "uncovered": [[0,0,width,height]],
                       "faint": [], "gutter": null, "grid": null})
            } else {
                json!({"status": format!("{:?}", review.status), "lines": lines,
                       "uncovered": uncovered, "faint": page.faint, "gutter": page.gutter,
                       "grid": grid})
            }
        }
        (Some(worker), None) => {
            // One process per attempt so the runner can measure peak RSS independently.
            let start = Instant::now();
            let outcome = crop.recognize(
                Path::new(&worker),
                Duration::from_secs(90),
                &AtomicBool::new(false),
            );
            let (status, text) = match outcome {
                Ok(Some(text)) => ("text".to_owned(), text),
                Ok(None) => ("no_text".to_owned(), String::new()),
                Err(error) => (format!("{error:?}"), String::new()),
            };
            json!({"status": status, "text": text, "elapsed_ms": start.elapsed().as_millis()})
        }
        _ => return Err("unexpected arguments".into()),
    };
    println!("{result}");
    Ok(())
}
