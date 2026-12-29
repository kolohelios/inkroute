//! Explicit local recognition of a single raw grayscale crop.
#![forbid(unsafe_code)]
#![cfg_attr(not(test), deny(clippy::unwrap_used))]

use inkroute::{Crop, Failure};
use rustix::event::{poll, PollFd, PollFlags, Timespec};
use rustix::fs::{fstat, FileType};
use rustix::io::Errno;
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
const SUPERVISION_INTERVAL: Duration = Duration::from_millis(10);

#[derive(Debug)]
enum CliError {
    Usage,
    InvalidCrop,
    InvalidParent,
    ParentLost,
    Disconnected,
    Supervise,
    Read,
    Write,
}

struct Args {
    worker: PathBuf,
    width: u32,
    height: u32,
    timeout: Duration,
    supervisor: Option<Supervisor>,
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
    let mut cancel_on_disconnect = false;
    while let Some(flag) = args.next() {
        if flag == "--cancel-on-disconnect" {
            if cancel_on_disconnect {
                return Err(CliError::Usage);
            }
            cancel_on_disconnect = true;
            continue;
        }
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
    if cancel_on_disconnect && parent.is_none() {
        return Err(CliError::Usage);
    }
    Ok(Args {
        worker: worker.ok_or(CliError::Usage)?,
        width: width.ok_or(CliError::Usage)?,
        height: height.ok_or(CliError::Usage)?,
        timeout: Duration::from_millis(u64::from(timeout_ms.unwrap_or(MAX_TIMEOUT_MS))),
        supervisor: parent.map(|parent| Supervisor {
            parent,
            cancel_on_disconnect,
        }),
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

#[derive(Clone, Copy)]
struct Supervisor {
    parent: Pid,
    cancel_on_disconnect: bool,
}

impl Supervisor {
    fn validate(self) -> Result<(), CliError> {
        if self.cancel_on_disconnect {
            let stat = fstat(io::stdout()).map_err(|_| CliError::Usage)?;
            if FileType::from_raw_mode(stat.st_mode) != FileType::Fifo {
                return Err(CliError::Usage);
            }
        }
        if getppid() != Some(self.parent) {
            return Err(CliError::InvalidParent);
        }
        Ok(())
    }

    fn check(self) -> Result<(), CliError> {
        if getppid() != Some(self.parent) {
            return Err(CliError::ParentLost);
        }
        if self.cancel_on_disconnect {
            let stdout = io::stdout();
            let closed = PollFlags::HUP | PollFlags::ERR | PollFlags::NVAL;
            // Darwin needs IN to report HUP on a pipe's write end; Linux reports ERR.
            let mut fds = [PollFd::new(
                &stdout,
                PollFlags::IN | PollFlags::HUP | PollFlags::ERR,
            )];
            loop {
                match poll(&mut fds, Some(&Timespec::default())) {
                    Err(Errno::INTR) => continue,
                    Err(_) => return Err(CliError::Supervise),
                    Ok(_) if fds[0].revents().intersects(closed) => {
                        return Err(CliError::Disconnected);
                    }
                    Ok(_) => break,
                }
            }
        }
        Ok(())
    }
}

fn read_supervised(count: u64, supervisor: Supervisor) -> Result<Vec<u8>, CliError> {
    let (send, receive) = mpsc::channel();
    // This is a one-shot CLI: on cancellation the process exits even if
    // the detached reader is blocked. No stdin flags are changed.
    thread::Builder::new()
        .spawn(move || {
            let _ = send.send(read_pixels(count));
        })
        .map_err(|_| CliError::Supervise)?;
    loop {
        supervisor.check()?;
        match receive.recv_timeout(SUPERVISION_INTERVAL) {
            Ok(result) => {
                supervisor.check()?;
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
    supervisor: Supervisor,
) -> Result<Result<Option<String>, Failure>, CliError> {
    let cancelled = AtomicBool::new(false);
    thread::scope(|scope| {
        let (stop, stopped) = mpsc::channel::<()>();
        let cancelled = &cancelled;
        let monitor = thread::Builder::new()
            .spawn_scoped(scope, move || loop {
                if let Err(error) = supervisor.check() {
                    cancelled.store(true, Ordering::Relaxed);
                    return Err(error);
                }
                if stopped.recv_timeout(SUPERVISION_INTERVAL) != Err(RecvTimeoutError::Timeout) {
                    return Ok(());
                }
            })
            .map_err(|_| CliError::Supervise)?;
        supervisor.check()?;
        let result = crop.recognize(&args.worker, args.timeout, cancelled);
        drop(stop);
        monitor.join().map_err(|_| CliError::Supervise)??;
        Ok(result)
    })
}

fn run() -> Result<(), CliError> {
    let args = parse_args()?;
    if let Some(supervisor) = args.supervisor {
        supervisor.validate()?;
    }
    let count = u64::from(args.width) * u64::from(args.height);
    if count > MAX_PIXELS {
        return Err(CliError::InvalidCrop);
    }

    let pixels = match args.supervisor {
        Some(supervisor) => read_supervised(count, supervisor)?,
        None => read_pixels(count)?,
    };
    let crop = Crop::new(args.width, args.height, &pixels).map_err(|_| CliError::InvalidCrop)?;
    let result = match args.supervisor {
        Some(supervisor) => recognize_supervised(&crop, &args, supervisor)?,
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
    if let Some(supervisor) = args.supervisor {
        supervisor.check()?;
    }
    let written = serde_json::to_writer(&mut out, &reply)
        .map_err(|_| CliError::Write)
        .and_then(|()| out.write_all(b"\n").map_err(|_| CliError::Write))
        .and_then(|()| out.flush().map_err(|_| CliError::Write));
    if written.is_err() {
        // The reader can close between the final supervision check and write.
        if let Some(supervisor) = args.supervisor.filter(|s| s.cancel_on_disconnect) {
            supervisor.check()?;
        }
    }
    written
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
                CliError::Disconnected => ("disconnected", 1),
                CliError::Supervise => ("supervise_failed", 1),
                CliError::Read => ("read_failed", 1),
                CliError::Write => ("write_failed", 1),
            };
            let _ = writeln!(io::stderr().lock(), "inkroute-recognize: {message}");
            ExitCode::from(code)
        }
    }
}
