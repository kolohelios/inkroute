use super::{invoke, verify, Dispatch, Target};
use crate::authorization::{digest, normal, RevCity, Revocation, Revoker, REVCITY_GATE};
use crate::evidence::{decode, Alternatives, Evidence};
use crate::{Crop, Failure};
use sha2::{Digest, Sha256};
use std::path::Path;
use std::process::Command;
use std::time::{Duration, Instant};

/// A single synthetic line, supplied only after host authorization. Not a page
/// permit. The caller must trust the configuration, monitor parent/deadline,
/// own child reaping and recheck revocation immediately before publication.
pub struct EvidenceGrant<'a> {
    crop: Crop<'a>,
    runtime: RevCity,
    state: Revocation,
}

impl<'a> EvidenceGrant<'a> {
    pub fn new(crop: Crop<'a>, mut runtime: RevCity) -> Result<Self, Failure> {
        if crop.width > 16 * crop.height {
            return Err(Failure::InvalidCrop);
        }
        if runtime.pin.len() != 64
            || !runtime.pin.bytes().all(|b| b.is_ascii_hexdigit())
            || !normal(&runtime.worker)
            || !normal(&runtime.python)
            || !normal(&runtime.verifier)
        {
            return Err(Failure::Unavailable);
        }
        runtime.pin.make_ascii_lowercase();
        Ok(Self {
            crop,
            runtime,
            state: Revocation::new(),
        })
    }

    pub fn revoker(&self) -> Revoker {
        Revoker(self.state.clone())
    }

    /// Uses the same nonblocking RevCity slot and independent installation
    /// verifier as page execution. A failed integrity check withholds all text.
    pub fn execute_local(self) -> Result<Evidence, Failure> {
        let dispatch = Dispatch(&self.state);
        let check = || {
            if dispatch.revoked() {
                Err(Failure::Cancelled)
            } else {
                Ok(())
            }
        };
        check()?;
        let _slot = REVCITY_GATE.try_lock().map_err(|_| Failure::Unavailable)?;
        let RevCity {
            worker,
            pin,
            python,
            verifier,
        } = self.runtime;
        let launcher = digest::launcher(&worker).ok_or(Failure::Unavailable)?;
        let verify_install = || {
            check()?;
            let valid = verify(&worker, &pin, &python, &verifier, &dispatch)
                && digest::launcher(&worker) == Some(launcher);
            check()?;
            valid.then_some(()).ok_or(Failure::Unavailable)
        };
        verify_install()?;
        let result = capture(&worker, &self.crop, &dispatch);
        verify_install()?;
        let (text, alternatives) = interpret(&result?, &dispatch)?;
        let crop_sha256 = format!("{:x}", Sha256::digest(self.crop.pixels));
        check()?;
        Ok(Evidence {
            version: 1,
            review_required: true,
            calibrated: false,
            engine: "revcity-july-2025",
            runtime_sha256: pin,
            crop_sha256,
            width: self.crop.width,
            height: self.crop.height,
            text,
            alternatives,
        })
    }
}

// Both call sites already hold the shared RevCity gate and bracket the
// attempt with verification. Never acquire a second grant for a page crop.
pub(super) fn capture(
    worker: &Path,
    crop: &Crop<'_>,
    dispatch: &Dispatch<'_>,
) -> Result<Vec<u8>, Failure> {
    let mut command = Command::new(worker);
    command.arg("--inkroute-revcity-evidence-v1");
    invoke(command, &crop.worker_frame(), Target::Evidence, dispatch).map_err(|_| Failure::Failed)
}

pub(super) fn interpret(
    bytes: &[u8],
    dispatch: &Dispatch<'_>,
) -> Result<(String, Option<Alternatives>), Failure> {
    let deadline = Instant::now() + Duration::from_secs(10);
    decode(bytes, || {
        if dispatch.revoked() {
            return Err(Failure::Cancelled);
        }
        (Instant::now() < deadline)
            .then_some(())
            .ok_or(Failure::Timeout)
    })
}
