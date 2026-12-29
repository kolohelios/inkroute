//! Offline planning only. The process never opens a document or starts a recognizer.
#![cfg_attr(not(test), deny(clippy::unwrap_used))]

use std::io::{self, Read, Write};
use std::process::ExitCode;

mod plan;

const HELP: &str = "inkroute plan < request.json\n\nPlan local recognition for labeled page regions. No OCR, file access or network.\nOne version 1 JSON request on stdin, one unverified plan on stdout.";
const MAX_INPUT: u64 = 256 * 1024;

fn run() -> Result<(), (&'static str, u8)> {
    let mut args = std::env::args_os().skip(1);
    let command = args.next();
    if args.next().is_some() {
        return Err(("usage", 2));
    }
    let mut out = io::stdout().lock();
    match command.as_deref().and_then(|arg| arg.to_str()) {
        Some("--help" | "-h") => writeln!(out, "{HELP}"),
        Some("--version" | "-V") => writeln!(out, "inkroute {}", env!("CARGO_PKG_VERSION")),
        Some("plan") => {
            let mut bytes = Vec::new();
            io::stdin()
                .take(MAX_INPUT + 1)
                .read_to_end(&mut bytes)
                .map_err(|_| ("read_failed", 1))?;
            if bytes.len() as u64 > MAX_INPUT {
                return Err(("too_large", 2));
            }
            let encoded = plan::build(&bytes).map_err(|code| (code, 2))?;
            writeln!(out, "{encoded}")
        }
        _ => return Err(("usage", 2)),
    }
    .map_err(|_| ("write_failed", 1))
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err((code, status)) => {
            eprintln!("inkroute: {code}");
            ExitCode::from(status)
        }
    }
}
