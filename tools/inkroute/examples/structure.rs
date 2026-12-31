//! Offline visual proposals only. No OCR workers, reference input or page template.
#![forbid(unsafe_code)]
use inkroute::{
    png::decode_color_png,
    structure::{detect, diagram, forms, mixed},
};
use std::{
    io::{self, Read},
    process::ExitCode,
};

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
