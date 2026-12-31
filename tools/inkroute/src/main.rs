//! Offline planning, with standalone drafting only in the opt-in draft build.
#![forbid(unsafe_code)]
#![cfg_attr(not(test), deny(clippy::unwrap_used))]

#[cfg(feature = "draft-cli")]
mod draft_cli;

use inkroute::plan::{build, MAX_INPUT};
use std::io::{self, Read, Write};
use std::process::ExitCode;

const HELP: &str = "inkroute plan < request.json\n\nPlan local recognition for labeled page regions. No OCR, file access or network.\nOne version 1 JSON request on stdin, one unverified plan on stdout.";

fn plan(mut args: impl Iterator<Item = std::ffi::OsString>) -> Result<(), (&'static str, u8)> {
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
                .take(MAX_INPUT as u64 + 1)
                .read_to_end(&mut bytes)
                .map_err(|_| ("read_failed", 1))?;
            let encoded = build(&bytes).map_err(|code| (code, 2))?;
            writeln!(out, "{encoded}")
        }
        _ => return Err(("usage", 2)),
    }
    .map_err(|_| ("write_failed", 1))
}

fn main() -> ExitCode {
    let args = std::env::args_os().skip(1);
    #[cfg(feature = "draft-cli")]
    let args = {
        let mut args = args.peekable();
        if args.peek().is_some_and(|arg| arg == "transcribe") {
            return draft_cli::transcribe::run(args.skip(1));
        }
        if args.peek().is_some_and(|arg| arg == "draft") {
            return draft_cli::run(args.skip(1));
        }
        args
    };
    match plan(args) {
        Ok(()) => ExitCode::SUCCESS,
        Err((code, status)) => {
            eprintln!("inkroute: {code}");
            ExitCode::from(status)
        }
    }
}
