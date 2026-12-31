//! Single-use native launcher for the separately packaged synthetic draft.
mod args;
mod bundle;
mod pipes;
mod review;
pub(super) mod transcribe;

use inkroute::authorization::DraftGrant;
use inkroute::png::decode_png;
use inkroute::Crop;
use rustix::process::{getppid, Pid};
use signal_hook::consts::{SIGINT, SIGTERM};
use std::ffi::OsString;
use std::io::{self, Write};
use std::path::Path;
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

const PAGE_BUDGET: Duration = Duration::from_secs(180);
const INTERVAL: Duration = Duration::from_millis(50);

#[derive(Debug, PartialEq, Eq)]
enum Error {
    Configuration,
    Exists,
    Usage,
    InvalidImage,
    Cancelled,
    Failed,
}

struct Watch {
    parent: Option<Pid>,
    deadline: Instant,
    interrupted: Arc<AtomicBool>,
}

impl Watch {
    fn check(&self) -> Result<(), Error> {
        if self.interrupted.load(Ordering::SeqCst)
            || getppid() != self.parent
            || Instant::now() >= self.deadline
        {
            Err(Error::Cancelled)
        } else {
            Ok(())
        }
    }

    fn execute(&self, grant: DraftGrant<'_>) -> Result<Vec<u8>, Error> {
        self.supervise(grant.revoker(), || {
            grant.execute_local().map_err(|_| Error::Failed)
        })
    }

    fn supervise<T>(
        &self,
        revoker: inkroute::authorization::Revoker,
        execute: impl FnOnce() -> Result<T, Error>,
    ) -> Result<T, Error> {
        thread::scope(|scope| {
            let (stop, stopped) = mpsc::channel::<()>();
            // The signal handlers only set an atomic flag. This thread can
            // acquire the dispatch lock and revoke during verifier or OCR I/O.
            let monitor = thread::Builder::new()
                .spawn_scoped(scope, move || loop {
                    if self.check().is_err() {
                        revoker.revoke();
                        return;
                    }
                    if stopped.recv_timeout(INTERVAL) != Err(RecvTimeoutError::Timeout) {
                        return;
                    }
                })
                .map_err(|_| Error::Failed)?;
            self.check()?;
            let result = execute();
            drop(stop);
            monitor.join().map_err(|_| Error::Failed)?;
            self.check()?;
            // Stale also covers installation drift: only an observed signal,
            // parent change or expired budget is a CLI cancellation.
            result
        })
    }

    fn process(&self, parsed: args::Parsed) -> Result<(), Error> {
        let args::Parsed {
            options,
            revcity_evidence,
        } = parsed;
        let data = pipes::read_page(|| self.check())?;
        let page = decode_png(&data).map_err(|_| Error::InvalidImage)?;
        drop(data);
        self.check()?;
        let source = Crop::new(page.width, page.height, &page.pixels).map_err(|_| Error::Failed)?;
        let grant = DraftGrant::new(&source, options).map_err(|_| Error::Failed)?;
        let grant = if revcity_evidence {
            grant.with_revcity_evidence().map_err(|_| Error::Failed)?
        } else {
            grant
        };
        let report = self.execute(grant)?;
        pipes::publish(&report, || self.check())
    }
}

fn launch(args: &[OsString], parent: Option<Pid>) -> Result<(), Error> {
    if args.len() == 1 && args[0] == "--help" {
        return writeln!(io::stdout().lock(), "{}", args::USAGE).map_err(|_| Error::Failed);
    }
    // These are build-time bindings, never looked up in the caller's environment.
    let root = Path::new(option_env!("INKROUTE_DRAFT_ROOT").ok_or(Error::Failed)?);
    let python = Path::new(option_env!("INKROUTE_DRAFT_PYTHON").ok_or(Error::Failed)?);
    let parsed = args::parse(
        args,
        &root.join("libexec/inkroute-recognize"),
        python,
        &root.join("lib/inkroute/adapters/revcity/runtime_pin.py"),
    )
    .ok_or(Error::Usage)?;
    let watch = monitor(parent)?;
    let result = watch.process(parsed);
    watch.check()?;
    result
}

fn monitor(parent: Option<Pid>) -> Result<Watch, Error> {
    let watch = Watch {
        parent,
        deadline: Instant::now() + PAGE_BUDGET,
        interrupted: Arc::new(AtomicBool::new(false)),
    };
    for sig in [SIGINT, SIGTERM] {
        signal_hook::flag::register(sig, watch.interrupted.clone()).map_err(|_| Error::Failed)?;
    }
    Ok(watch)
}

pub(super) fn run(args: impl Iterator<Item = OsString>) -> ExitCode {
    let parent = getppid();
    // Keep one argument beyond the longest valid invocation to reject extras.
    let args: Vec<_> = args.take(16).collect();
    let (message, code) = match launch(&args, parent) {
        Ok(()) => return ExitCode::SUCCESS,
        Err(Error::Usage) => ("usage", 2),
        Err(Error::InvalidImage) => ("invalid_image", 2),
        Err(Error::Cancelled) => ("cancelled", 1),
        Err(Error::Failed | Error::Configuration | Error::Exists) => ("failed", 1),
    };
    let _ = writeln!(io::stderr().lock(), "inkroute draft: {message}");
    ExitCode::from(code)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn expired_budget_prevents_input_and_publication() {
        let watch = Watch {
            parent: getppid(),
            deadline: Instant::now(),
            interrupted: Arc::new(AtomicBool::new(false)),
        };
        assert_eq!(pipes::read_page(|| watch.check()), Err(Error::Cancelled));
        assert_eq!(
            pipes::publish(b"discard", || watch.check()),
            Err(Error::Cancelled)
        );
    }
}
