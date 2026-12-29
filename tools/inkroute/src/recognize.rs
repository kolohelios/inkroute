//! Explicit local recognition of a single raw grayscale crop.
#![forbid(unsafe_code)]
#![cfg_attr(not(test), deny(clippy::unwrap_used))]

use inkroute::{Crop, Failure};
use rustix::process::{getppid, Pid};
use serde::Serialize;
use std::io::{self, Read, Write};
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::thread;
use std::time::Duration;

const MAX_PIXELS: u64 = 4 * 1024 * 1024;
const MAX_TIMEOUT_MS: u32 = 90_000;
const PARENT_CHECK_INTERVAL: Duration = Duration::from_millis(10);

#[derive(Debug)]
enum CliError {
    Usage,
    InvalidCrop,
    InvalidParent,
    ParentLost,
    Supervise,
    Read,
    Write,
}

struct Args {
    worker: PathBuf,
    width: u32,
    height: u32,
    timeout: Duration,
    parent: Option<Pid>,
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
    let (mut worker, mut width, mut height, mut timeout_ms, mut parent) =
        (None, None, None, None, None);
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
            Some("--parent-pid") if parent.is_none() => {
                let raw = i32::try_from(positive_decimal(&value)?).map_err(|_| CliError::Usage)?;
                if raw <= 1 {
                    return Err(CliError::Usage);
                }
                parent = Some(Pid::from_raw(raw).ok_or(CliError::Usage)?);
            }
            _ => return Err(CliError::Usage),
        }
    }
    Ok(Args {
        worker: worker.ok_or(CliError::Usage)?,
        width: width.ok_or(CliError::Usage)?,
        height: height.ok_or(CliError::Usage)?,
        timeout: Duration::from_millis(u64::from(timeout_ms.unwrap_or(MAX_TIMEOUT_MS))),
        parent,
    })
}

#[derive(Serialize)]
struct Reply {
    version: u8,
    status: &'static str,
    text: Option<String>,
}

fn read_pixels(count: u64) -> Result<Vec<u8>, CliError> {
    // Read at most one extra byte to distinguish exact-length EOF from trailing data.
    let mut pixels = Vec::new();
    io::stdin()
        .lock()
        .take(count + 1)
        .read_to_end(&mut pixels)
        .map_err(|_| CliError::Read)?;
    Ok(pixels)
}

fn check_parent(parent: Pid) -> Result<(), CliError> {
    if getppid() == Some(parent) {
        Ok(())
    } else {
        Err(CliError::ParentLost)
    }
}

fn read_supervised(count: u64, parent: Pid) -> Result<Vec<u8>, CliError> {
    let (send, receive) = mpsc::channel();
    // This is a one-shot CLI: on parent loss main returns and the process
    // exits even if the detached reader is blocked. No stdin flags are changed.
    thread::Builder::new()
        .spawn(move || {
            let _ = send.send(read_pixels(count));
        })
        .map_err(|_| CliError::Supervise)?;
    loop {
        check_parent(parent)?;
        match receive.recv_timeout(PARENT_CHECK_INTERVAL) {
            Ok(result) => {
                check_parent(parent)?;
                return result;
            }
            Err(RecvTimeoutError::Timeout) => (),
            Err(RecvTimeoutError::Disconnected) => return Err(CliError::Read),
        }
    }
}

fn recognize_supervised(
    crop: &Crop<'_>,
    args: &Args,
    parent: Pid,
) -> Result<Result<Option<String>, Failure>, CliError> {
    let cancelled = AtomicBool::new(false);
    let result = thread::scope(|scope| {
        let (stop, stopped) = mpsc::channel::<()>();
        let cancelled = &cancelled;
        thread::Builder::new()
            .spawn_scoped(scope, move || loop {
                if check_parent(parent).is_err() {
                    cancelled.store(true, Ordering::Relaxed);
                    break;
                }
                if stopped.recv_timeout(PARENT_CHECK_INTERVAL) != Err(RecvTimeoutError::Timeout) {
                    break;
                }
            })
            .map_err(|_| CliError::Supervise)?;
        check_parent(parent)?;
        let result = crop.recognize(&args.worker, args.timeout, cancelled);
        drop(stop);
        Ok(result)
    })?;
    if cancelled.load(Ordering::Relaxed) {
        return Err(CliError::ParentLost);
    }
    Ok(result)
}

fn run() -> Result<(), CliError> {
    let args = parse_args()?;
    if let Some(parent) = args.parent {
        check_parent(parent).map_err(|_| CliError::InvalidParent)?;
    }
    let count = u64::from(args.width) * u64::from(args.height);
    if count > MAX_PIXELS {
        return Err(CliError::InvalidCrop);
    }

    let pixels = match args.parent {
        Some(parent) => read_supervised(count, parent)?,
        None => read_pixels(count)?,
    };
    let crop = Crop::new(args.width, args.height, &pixels).map_err(|_| CliError::InvalidCrop)?;
    let result = match args.parent {
        Some(parent) => recognize_supervised(&crop, &args, parent)?,
        None => crop.recognize(&args.worker, args.timeout, &AtomicBool::new(false)),
    };
    let (status, text) = match result {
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
    if let Some(parent) = args.parent {
        check_parent(parent)?;
    }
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
                CliError::InvalidParent => ("invalid_parent", 2),
                CliError::ParentLost => ("parent_lost", 1),
                CliError::Supervise => ("supervise_failed", 1),
                CliError::Read => ("read_failed", 1),
                CliError::Write => ("write_failed", 1),
            };
            let _ = writeln!(io::stderr().lock(), "inkroute-recognize: {message}");
            ExitCode::from(code)
        }
    }
}
