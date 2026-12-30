//! Evaluation driver and private layout helper for the opt-in draft package.
use inkroute::layout::Layout;
use inkroute::Crop;
use serde_json::json;
use std::io::{self, Read};
use std::path::Path;
use std::sync::atomic::AtomicBool;
use std::time::{Duration, Instant};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let width = args.next().ok_or("missing width")?.parse()?;
    let height = args.next().ok_or("missing height")?.parse()?;
    let mut bytes = Vec::new();
    io::stdin()
        .take(4 * 1024 * 1024 + 1)
        .read_to_end(&mut bytes)?;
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
        (Some(mode), None) if mode == "--draft-print-v5" => {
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
