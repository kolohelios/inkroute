//! Supervise the recognition CLI and the separate opt-in RevCity evidence worker.
mod line;
pub use line::EvidenceGrant;
mod paths;
mod reply;
mod transport;

use super::{Dispatch, PageGrant, Report};
use crate::execution::{Abort, Frame};
use crate::plan::Engine;
use crate::Failure;
use std::path::Path;
use std::process::Command;
use transport::{invoke, Target};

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
            |_, worker, frame, dispatch| Ok(recognize(recognizer, worker, frame, dispatch)),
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

fn recognize(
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
