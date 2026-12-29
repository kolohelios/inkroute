//! Explicit local recognition of a single raw grayscale crop.
#![forbid(unsafe_code)]
#![cfg_attr(not(test), deny(clippy::unwrap_used))]

use inkroute::{Crop, Failure};
use serde::Serialize;
use std::io::{self, Read, Write};
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::atomic::AtomicBool;
use std::time::Duration;

const MAX_PIXELS: u64 = 4 * 1024 * 1024;
const MAX_TIMEOUT_MS: u32 = 90_000;

#[derive(Debug)]
enum CliError {
    Usage,
    InvalidCrop,
    Read,
    Write,
}

struct Args {
    worker: PathBuf,
    width: u32,
    height: u32,
    timeout: Duration,
}

fn positive_decimal(value: &std::ffi::OsStr) -> Result<u32, CliError> {
    let value = value.to_str().ok_or(CliError::Usage)?;
    if !value.bytes().all(|byte| byte.is_ascii_digit()) {
        return Err(CliError::Usage);
    }
    match value.parse() {
        Ok(n) if n > 0 => Ok(n),
        _ => Err(CliError::Usage),
    }
}

fn parse_args() -> Result<Args, CliError> {
    let mut args = std::env::args_os().skip(1);
    let (mut worker, mut width, mut height, mut timeout_ms) = (None, None, None, None);
    while let Some(flag) = args.next() {
        let value = args.next().ok_or(CliError::Usage)?;
        match flag.to_str() {
            Some("--worker") if worker.is_none() => {
                let path = PathBuf::from(value);
                if !path.is_absolute() {
                    return Err(CliError::Usage);
                }
                worker = Some(path);
            }
            Some("--width") if width.is_none() => width = Some(positive_decimal(&value)?),
            Some("--height") if height.is_none() => height = Some(positive_decimal(&value)?),
            Some("--timeout-ms") if timeout_ms.is_none() => {
                let ms = positive_decimal(&value)?;
                if ms > MAX_TIMEOUT_MS {
                    return Err(CliError::Usage);
                }
                timeout_ms = Some(ms);
            }
            _ => return Err(CliError::Usage),
        }
    }
    Ok(Args {
        worker: worker.ok_or(CliError::Usage)?,
        width: width.ok_or(CliError::Usage)?,
        height: height.ok_or(CliError::Usage)?,
        timeout: Duration::from_millis(u64::from(timeout_ms.unwrap_or(MAX_TIMEOUT_MS))),
    })
}

#[derive(Serialize)]
struct Reply {
    version: u8,
    status: &'static str,
    text: Option<String>,
}

fn run() -> Result<(), CliError> {
    let args = parse_args()?;
    let count = u64::from(args.width) * u64::from(args.height);
    if count > MAX_PIXELS {
        return Err(CliError::InvalidCrop);
    }

    // Read at most one extra byte to distinguish exact-length EOF from trailing data.
    let mut pixels = Vec::new();
    io::stdin()
        .lock()
        .take(count + 1)
        .read_to_end(&mut pixels)
        .map_err(|_| CliError::Read)?;
    let crop = Crop::new(args.width, args.height, &pixels).map_err(|_| CliError::InvalidCrop)?;

    let (status, text) = match crop.recognize(&args.worker, args.timeout, &AtomicBool::new(false)) {
        Ok(Some(text)) => ("text", Some(text)),
        Ok(None) => ("no_text", None),
        Err(Failure::Unavailable) => ("unavailable", None),
        Err(Failure::Timeout) => ("timeout", None),
        Err(Failure::Malformed) => ("malformed", None),
        Err(Failure::Truncated) => ("truncated", None),
        Err(Failure::Failed) => ("failed", None),
        Err(Failure::Cancelled) => ("cancelled", None),
        Err(Failure::InvalidCrop) => return Err(CliError::InvalidCrop),
    };
    let reply = Reply {
        version: 1,
        status,
        text,
    };
    let mut out = io::stdout().lock();
    serde_json::to_writer(&mut out, &reply).map_err(|_| CliError::Write)?;
    out.write_all(b"\n").map_err(|_| CliError::Write)?;
    out.flush().map_err(|_| CliError::Write)
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            let (message, code) = match error {
                CliError::Usage => ("usage", 2),
                CliError::InvalidCrop => ("invalid_crop", 2),
                CliError::Read => ("read_failed", 1),
                CliError::Write => ("write_failed", 1),
            };
            let _ = writeln!(io::stderr().lock(), "inkroute-recognize: {message}");
            ExitCode::from(code)
        }
    }
}
