//! Host-local grant for a prepared page. Not proof of consent.
//! Use `PageGrant::execute_local` for supervised recognition and verification.

mod digest;
mod draft;
mod revoke;
mod supervision;
#[cfg(feature = "draft-cli")]
pub mod transcribe;

pub use draft::{DraftGrant, DraftOptions, RevCity};
pub use supervision::EvidenceGrant;
pub(crate) use supervision::Reading;

use crate::execution::{Abort, Execution, Frame, PreparedPage};
use crate::plan::Engine;
use revoke::Revocation;
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, TryLockError};

static REVCITY_GATE: Mutex<()> = Mutex::new(());
type Launchers = BTreeMap<Engine, Option<[u8; 32]>>;

/// A handle can stop this page but cannot authorize work.
#[derive(Clone)]
pub struct Revoker(Revocation);

impl Revoker {
    pub fn revoke(&self) {
        self.0.revoke();
    }

    pub fn revoked(&self) -> bool {
        self.0.revoked()
    }
}

/// Borrowed only during a trusted verification or recognition callback.
pub struct Dispatch<'a>(&'a Revocation);

impl Dispatch<'_> {
    pub fn revoked(&self) -> bool {
        self.0.revoked()
    }

    /// Serialize a short spawn or nonblocking write with revocation. Never
    /// reenter the gate, hash files, or wait for worker I/O inside `op`.
    pub fn authorized<T>(&self, op: impl FnOnce() -> T) -> Result<T, Abort> {
        self.0.authorized(op)
    }
}

#[derive(Debug, PartialEq, Eq)]
pub enum Attempt<T> {
    /// Missing Vision launcher or busy RevCity slot. No runtime verification.
    Unavailable,
    Dispatched {
        reply: T,
        runtime_sha256: Option<String>,
    },
}

#[derive(Debug)]
pub struct Report<T> {
    pub page_sha256: [u8; 32],
    pub launchers: Launchers,
    /// Metadata is the SHA-256 of each padded grayscale frame.
    pub execution: Execution<[u8; 32], Attempt<T>>,
}

/// Owns the validated schedule, worker configuration and pin. The pixels remain
/// immutably borrowed; the caller cannot substitute a new page at execution.
///
/// ```compile_fail
/// use inkroute::authorization::PageGrant;
/// fn reuse(grant: PageGrant<'_>) {
///     let first = grant;
///     let second = grant;
/// }
/// ```
pub struct PageGrant<'a> {
    prepared: PreparedPage<'a>,
    workers: BTreeMap<Engine, PathBuf>,
    pin: Option<String>,
    state: Revocation,
}

fn normal(path: &Path) -> bool {
    let raw = path.as_os_str().as_bytes();
    path.is_absolute()
        && raw.len() <= 4096
        && !raw.contains(&0)
        && (raw == b"/"
            || raw[1..]
                .split(|&c| c == b'/')
                .all(|s| !matches!(s, b"" | b"." | b"..")))
}

impl<'a> PageGrant<'a> {
    /// Issue only after host authorization. No launcher is opened here.
    pub fn new(
        prepared: PreparedPage<'a>,
        workers: BTreeMap<Engine, PathBuf>,
        revcity_pin: Option<String>,
    ) -> Result<Self, Abort> {
        Self::with_state(prepared, workers, revcity_pin, Revocation::new())
    }

    fn with_state(
        prepared: PreparedPage<'a>,
        workers: BTreeMap<Engine, PathBuf>,
        revcity_pin: Option<String>,
        state: Revocation,
    ) -> Result<Self, Abort> {
        let plan = prepared.plan();
        if !workers.keys().eq(plan.available.iter()) || workers.values().any(|p| !normal(p)) {
            return Err(Abort::InvalidPlan);
        }
        let active = plan
            .steps
            .iter()
            .any(|step| step.engines.contains(&Engine::Revcity));
        let pin = match revcity_pin {
            Some(s) if s.len() == 64 && s.bytes().all(|c| c.is_ascii_hexdigit()) => {
                Some(s.to_ascii_lowercase())
            }
            None if !active => None,
            _ => return Err(Abort::InvalidPlan),
        };
        Ok(Self {
            prepared,
            workers,
            pin,
            state,
        })
    }

    pub fn revoker(&self) -> Revoker {
        Revoker(self.state.clone())
    }

    /// Consume the grant. Both callbacks must guard every launch and input write
    /// via `Dispatch::authorized` and monitor revocation during active work.
    /// `verify` must check the physical RevCity installation against the supplied
    /// pin using an independent trusted verifier. Return ordinary worker failures
    /// as `Ok(reply)` so postverification still runs; `Err` aborts the page.
    pub fn execute<T>(
        self,
        mut verify: impl FnMut(&Path, &str, &Dispatch<'_>) -> bool,
        mut recognize: impl FnMut(Engine, &Path, &Frame, &Dispatch<'_>) -> Result<T, Abort>,
    ) -> Result<Report<T>, Abort> {
        let Self {
            prepared,
            workers,
            pin,
            state,
        } = self;
        let dispatch = Dispatch(&state);
        let check = || (!state.revoked()).then_some(()).ok_or(Abort::Stale);
        check()?;
        let page_sha256 = Sha256::digest(prepared.page.pixels).into();
        let mut launchers = Launchers::new();
        for (&engine, path) in &workers {
            if !prepared
                .plan()
                .steps
                .iter()
                .any(|s| s.engines.contains(&engine))
            {
                continue;
            }
            check()?;
            let hash = digest::launcher(path);
            if engine == Engine::Revcity && hash.is_none() {
                return Err(Abort::Stale);
            }
            launchers.insert(engine, hash);
        }
        // Check *all* active launchers: a different engine may already have
        // supplied a candidate. These samples cannot prevent swaps between reads.
        let unchanged = || {
            for (engine, hash) in &launchers {
                check()?;
                if digest::launcher(&workers[engine]) != *hash {
                    return Err(Abort::Stale);
                }
            }
            check()
        };
        let execution = prepared.execute(
            || !state.revoked(),
            |frame| Sha256::digest(&frame.pixels).into(),
            |_, engine, frame| {
                if launchers[&engine].is_none() {
                    return Ok(Attempt::Unavailable);
                }
                let path = &workers[&engine];
                // Keep the nonblocking slot through both verifications and OCR.
                let _slot;
                let runtime = if engine == Engine::Revcity {
                    _slot = match REVCITY_GATE.try_lock() {
                        Ok(guard) => guard,
                        Err(TryLockError::WouldBlock) => return Ok(Attempt::Unavailable),
                        Err(TryLockError::Poisoned(_)) => return Err(Abort::Stale),
                    };
                    Some(pin.as_deref().ok_or(Abort::InvalidPlan)?)
                } else {
                    None
                };
                let mut verify_runtime = || {
                    check()?;
                    if runtime.is_some_and(|hash| !verify(path, hash, &dispatch)) {
                        return Err(Abort::Stale);
                    }
                    check()
                };
                verify_runtime()?;
                unchanged()?;
                let reply = recognize(engine, path, frame, &dispatch)?;
                verify_runtime()?;
                unchanged()?;
                Ok(Attempt::Dispatched {
                    reply,
                    runtime_sha256: runtime.map(str::to_owned),
                })
            },
        )?;
        unchanged()?;
        Ok(Report {
            page_sha256,
            launchers,
            execution,
        })
    }
}
