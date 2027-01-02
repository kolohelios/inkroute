//! Supervise the recognition CLI and the separate opt-in RevCity evidence worker.
mod line;
pub use line::EvidenceGrant;
mod paths;
mod reply;
mod transport;

use super::{Dispatch, PageGrant, Report};
use crate::evidence::Alternatives;
use crate::execution::{Abort, Frame};
use crate::plan::Engine;
use crate::{Crop, Failure};
use std::path::Path;
use std::process::Command;
use transport::{invoke, Target};

#[cfg(feature = "draft-cli")]
pub(super) fn cloud_broker(
    command: Command,
    request: &[u8],
    dispatch: &Dispatch<'_>,
) -> Result<Vec<u8>, ()> {
    invoke(command, request, Target::CloudBroker, dispatch)
}

#[cfg(feature = "draft-cli")]
pub(super) fn handwriting(
    command: Command,
    frame: Option<&Frame>,
    dispatch: &Dispatch<'_>,
) -> Result<Vec<u8>, Abort> {
    let Some(frame) = frame else {
        return invoke(command, b"", Target::Verifier, dispatch).map_err(|_| Abort::Stale);
    };
    let mut data = Vec::with_capacity(12 + frame.pixels.len());
    data.extend_from_slice(b"INK1");
    data.extend_from_slice(&frame.width.to_be_bytes());
    data.extend_from_slice(&frame.height.to_be_bytes());
    data.extend_from_slice(&frame.pixels);
    // A broken envelope or exit can mean runtime verification failed. Only
    // an explicitly framed inference failure can leave the grant usable.
    invoke(command, &data, Target::Handwriting, dispatch).map_err(|_| Abort::Stale)
}

#[cfg(feature = "draft-cli")]
pub(super) fn historical(
    command: Command,
    data: &[u8],
    dispatch: &Dispatch<'_>,
) -> Result<Vec<u8>, Abort> {
    #[cfg(target_os = "macos")]
    {
        invoke(command, data, Target::Historical, dispatch).map_err(|_| Abort::Stale)
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (command, data, dispatch);
        Err(Abort::InvalidPlan)
    }
}

pub(crate) struct Reading {
    pub text: Option<String>,
    pub alternatives: Option<Alternatives>,
}

impl PageGrant<'_> {
    /// Consume the grant using an operator-trusted absolute `inkroute-recognize`
    /// and, for active RevCity, `(host_python, runtime_pin_script)`. Never obtain
    /// these paths from the page, worker installation or environment search.
    ///
    /// Per-attempt recognition failures are data. Revocation or a failed
    /// integrity check withholds the whole page. The caller still owns the page
    /// deadline, parent monitoring and publication-time revocation check.
    pub fn execute_local(
        self,
        recognizer: &Path,
        verifier: Option<(&Path, &Path)>,
    ) -> Result<Report<Result<Option<String>, Failure>>, Abort> {
        self.supervised(recognizer, verifier, |_, worker, frame, dispatch| {
            recognize(recognizer, worker, frame, dispatch)
        })
    }

    pub(super) fn execute_draft(
        self,
        recognizer: &Path,
        verifier: Option<(&Path, &Path)>,
        evidence: bool,
    ) -> Result<Report<Result<Reading, Failure>>, Abort> {
        self.supervised(recognizer, verifier, |engine, worker, frame, dispatch| {
            if evidence && engine == Engine::Revcity {
                // Reuse exactly the scheduled padded pixels, not a second crop or OCR pass.
                let crop = Crop::new(frame.width, frame.height, &frame.pixels)?;
                let bytes = line::capture(worker, &crop, dispatch)?;
                let (text, alternatives) = line::interpret(&bytes, dispatch)?;
                Ok(Reading {
                    text: (!text.is_empty()).then_some(text),
                    alternatives,
                })
            } else {
                Ok(Reading {
                    text: recognize(recognizer, worker, frame, dispatch)?,
                    alternatives: None,
                })
            }
        })
    }

    fn supervised<T>(
        self,
        recognizer: &Path,
        verifier: Option<(&Path, &Path)>,
        mut run: impl FnMut(Engine, &Path, &Frame, &Dispatch<'_>) -> Result<T, Failure>,
    ) -> Result<Report<Result<T, Failure>>, Abort> {
        if !super::normal(recognizer) {
            return Err(Abort::InvalidPlan);
        }
        // Require configuration before comparison can launch Vision. Inspect
        // the paths only after RevCity admission, on each actual verification.
        let active = self
            .prepared
            .plan()
            .steps
            .iter()
            .any(|step| step.engines.contains(&Engine::Revcity));
        if active && verifier.is_none() {
            return Err(Abort::InvalidPlan);
        }
        self.execute(
            |worker, pin, dispatch| {
                verifier
                    .is_some_and(|(python, script)| verify(worker, pin, python, script, dispatch))
            },
            |engine, worker, frame, dispatch| Ok(run(engine, worker, frame, dispatch)),
        )
    }
}

fn verify(worker: &Path, pin: &str, python: &Path, script: &Path, dispatch: &Dispatch<'_>) -> bool {
    let Some(root) = paths::runtime(worker, python, script) else {
        return false;
    };
    let mut command = Command::new(python);
    command
        .arg("-IB")
        .arg(script)
        .arg("verify")
        .arg(root)
        .arg(pin);
    invoke(command, b"", Target::Verifier, dispatch).is_ok()
}

pub(super) fn recognize(
    recognizer: &Path,
    worker: &Path,
    frame: &Frame,
    dispatch: &Dispatch<'_>,
) -> Result<Option<String>, Failure> {
    let mut command = Command::new(recognizer);
    command
        .arg("--worker")
        .arg(worker)
        .arg("--width")
        .arg(frame.width.to_string())
        .arg("--height")
        .arg(frame.height.to_string())
        .args(["--timeout-ms", "90000", "--parent-pid"])
        .arg(std::process::id().to_string())
        .arg("--cancel-on-disconnect");
    let data = invoke(command, &frame.pixels, Target::Recognizer, dispatch)
        .map_err(|_| Failure::Failed)?;
    reply::decode(&data)
}
