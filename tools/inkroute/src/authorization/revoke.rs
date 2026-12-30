use std::sync::{Arc, Mutex};

use crate::execution::Abort;

/// Shared, irreversible revocation for callbacks after the grant is consumed.
#[derive(Clone)]
pub struct Revocation {
    revoked: Arc<Mutex<bool>>,
}

impl Revocation {
    pub(super) fn new() -> Self {
        Self {
            revoked: Arc::new(Mutex::new(false)),
        }
    }

    /// Permanently deny new operations on every clone.
    pub fn revoke(&self) {
        // Poisoned state already denies all operations.
        if let Ok(mut revoked) = self.revoked.lock() {
            *revoked = true;
        }
    }

    /// Check revocation without authorizing an operation. Poison counts as revoked.
    pub fn revoked(&self) -> bool {
        self.revoked.lock().map_or(true, |revoked| *revoked)
    }

    /// Serialize one short launch or write with revocation.
    /// Do not wait on the host or call back into this gate inside `op`.
    pub fn authorized<T>(&self, op: impl FnOnce() -> T) -> Result<T, Abort> {
        let revoked = self.revoked.lock().map_err(|_| Abort::Stale)?;
        if *revoked {
            return Err(Abort::Stale);
        }
        Ok(op())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{panic::catch_unwind, thread};

    #[test]
    fn revocation_crosses_threads() {
        let gate = Revocation::new();
        let other = gate.clone();
        assert_eq!(gate.authorized(|| 42), Ok(42));
        thread::spawn(move || other.revoke()).join().unwrap();
        assert!(gate.revoked());
        assert_eq!(gate.authorized::<()>(|| unreachable!()), Err(Abort::Stale));
    }

    #[test]
    fn poison_fails_closed() {
        let gate = Revocation::new();
        let other = gate.clone();
        assert!(catch_unwind(|| gate.authorized::<()>(|| panic!("poison gate"))).is_err());
        assert!(other.revoked());
        assert_eq!(other.authorized::<()>(|| unreachable!()), Err(Abort::Stale));
        other.revoke();
        assert!(gate.revoked());
    }

    #[test]
    fn denial_is_irreversible() {
        let gate = Revocation::new();
        let before = gate.clone();
        assert!(!gate.revoked());
        gate.revoke();
        let after = gate.clone();
        after.revoke();
        drop(gate);
        for clone in [before, after] {
            assert!(clone.revoked());
            assert_eq!(clone.authorized::<()>(|| unreachable!()), Err(Abort::Stale));
        }
    }
}
