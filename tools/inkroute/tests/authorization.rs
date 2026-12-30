#![cfg(feature = "local-recognition")]

use inkroute::{
    authorization::{Attempt, PageGrant},
    execution::{Abort, Outcome},
    plan::Engine,
    Crop,
};
use serde_json::json;
use std::{
    cell::Cell,
    collections::BTreeMap,
    fs,
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicUsize, Ordering},
        Mutex,
    },
};

use Engine::{AppleVision, Revcity};

static REVCITY: Mutex<()> = Mutex::new(());
static NEXT_DIR: AtomicUsize = AtomicUsize::new(0);
const BOTH: &[Engine] = &[AppleVision, Revcity];

struct Workers(PathBuf);

impl Workers {
    fn new() -> Self {
        loop {
            let id = NEXT_DIR.fetch_add(1, Ordering::Relaxed);
            let dir =
                std::env::temp_dir().join(format!("inkroute-grant-{}-{id}", std::process::id()));
            match fs::create_dir(&dir) {
                Ok(()) => return Self(dir.canonicalize().unwrap()),
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(e) => panic!("create {}: {e}", dir.display()),
            }
        }
    }

    fn worker(&self, name: &str, mode: u32) -> PathBuf {
        let path = self.0.join(name);
        fs::write(&path, name).unwrap(); // Never executed.
        fs::set_permissions(&path, fs::Permissions::from_mode(mode)).unwrap();
        path
    }
}

impl Drop for Workers {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn request(available: &[Engine], kinds: &[&str]) -> Vec<u8> {
    let regions: Vec<_> = kinds.iter().enumerate().map(|(i, kind)| {
        json!({"id": format!("r{i}"), "kind": kind, "bbox": [0, 0, 10_000, 10_000]})
    }).collect();
    json!({"version": 1, "page": 7, "available": available, "regions": regions})
        .to_string()
        .into_bytes()
}

fn rev_grant<'a>(page: &'a Crop<'_>, path: &Path, pin: String) -> PageGrant<'a> {
    let prepared = page
        .preflight_page(&request(&[Revcity], &["cursive_line"]))
        .unwrap();
    PageGrant::new(
        prepared,
        BTreeMap::from([(Revcity, path.to_owned())]),
        Some(pin),
    )
    .unwrap()
}

#[test]
fn validates_unused_worker_paths_and_supplied_pins() {
    let workers = Workers::new();
    let vision = workers.worker("vision", 0o700);
    let rev = workers.worker("rev", 0o700);
    let page = Crop::new(2, 2, &[0; 4]).unwrap();
    let input = request(BOTH, &["print"]);
    let prepared = || page.preflight_page(&input).unwrap();
    let map = |path| BTreeMap::from([(AppleVision, vision.clone()), (Revcity, path)]);

    let dir = &workers.0;
    let alias = dir.join("..").join(dir.file_name().unwrap()).join("rev");
    for path in [PathBuf::from("relative"), alias] {
        let invalid = PageGrant::new(prepared(), map(path), None);
        assert_eq!(invalid.err(), Some(Abort::InvalidPlan));
    }
    for pin in ["a".repeat(63), "g".repeat(64)] {
        let result = PageGrant::new(prepared(), map(rev.clone()), Some(pin));
        assert_eq!(result.err(), Some(Abort::InvalidPlan));
    }
    assert!(PageGrant::new(prepared(), map(rev), None).is_ok());
    let incomplete = PageGrant::new(prepared(), BTreeMap::from([(AppleVision, vision)]), None);
    assert_eq!(incomplete.err(), Some(Abort::InvalidPlan));
}

#[test]
fn active_revcity_needs_pin_and_launcher_even_when_aspect_limited() {
    let workers = Workers::new();
    let rev = workers.worker("rev", 0o700);
    let input = request(&[Revcity], &["cursive_line"]);
    let pixels = [0; 377];
    for width in [2, 377] {
        let page = Crop::new(width, 1, &pixels[..width as usize]).unwrap();
        let prepared = || page.preflight_page(&input).unwrap();
        let map = BTreeMap::from([(Revcity, rev.clone())]);
        let unpinned = PageGrant::new(prepared(), map.clone(), None);
        assert_eq!(unpinned.err(), Some(Abort::InvalidPlan));
        let invalid = PageGrant::new(prepared(), map, Some("g".repeat(64)));
        assert_eq!(invalid.err(), Some(Abort::InvalidPlan));

        let missing = BTreeMap::from([(Revcity, workers.0.join("missing"))]);
        let result = PageGrant::new(prepared(), missing, Some("a".repeat(64)))
            .unwrap()
            .execute::<()>(|_, _, _| unreachable!(), |_, _, _, _| unreachable!());
        assert_eq!(result.err(), Some(Abort::Stale), "page width {width}");
    }
}

#[test]
fn unavailable_vision_is_reported_without_dispatch() {
    let workers = Workers::new();
    let page = Crop::new(2, 2, &[7, 2, 13, 91]).unwrap();
    let input = request(&[AppleVision], &["print"]);
    let prepared = page.preflight_page(&input).unwrap();
    let map = BTreeMap::from([(AppleVision, workers.worker("vision", 0o600))]);
    let report = PageGrant::new(prepared, map, None)
        .unwrap()
        .execute::<()>(|_, _, _| unreachable!(), |_, _, _, _| unreachable!())
        .unwrap();
    assert_eq!(report.launchers, BTreeMap::from([(AppleVision, None)]));
    // Independent hashlib constants: four raw samples vs a 26x26 white frame.
    let hex = |bytes: [u8; 32]| bytes.map(|b| format!("{b:02x}")).concat();
    assert_eq!(
        hex(report.page_sha256),
        "bab2b3e04f6a2333586dd2c28ff3eb05a863752f9dbef75d5cf066ccee348498"
    );
    assert_eq!(
        hex(report.execution.metadata()[0].unwrap()),
        "03d7009149628a36d8b56ae207345af1c66551e115b90fe9cdfe62bfcfbe97de"
    );
    assert_eq!(
        report.execution.outcomes()[0],
        [Outcome::Attempted(Attempt::Unavailable)]
    );
}

#[test]
fn verifies_before_and_after_failed_ocr_with_normalized_pin() {
    let _lock = REVCITY.lock().unwrap();
    let workers = Workers::new();
    let rev = workers.worker("rev", 0o700);
    let page = Crop::new(2, 2, &[0; 4]).unwrap();
    let phase = Cell::new(0);
    let pin = "ab".repeat(32);
    let report = rev_grant(&page, &rev, pin.to_uppercase())
        .execute(
            |path, digest, dispatch| {
                assert_eq!(path, rev.as_path());
                assert_eq!(digest, pin.as_str());
                assert!(!dispatch.revoked());
                assert!(matches!(phase.replace(phase.get() + 1), 0 | 2));
                dispatch.authorized(|| true).unwrap()
            },
            |engine, path, frame, dispatch| {
                assert_eq!(phase.replace(2), 1);
                assert_eq!(
                    (engine, path, frame.bounds),
                    (Revcity, rev.as_path(), [0, 0, 2, 2])
                );
                dispatch.authorized(|| "failed")
            },
        )
        .unwrap();
    assert_eq!(phase.get(), 3);
    assert!(report.launchers[&Revcity].is_some());
    assert_eq!(
        report.execution.outcomes()[0],
        [Outcome::Attempted(Attempt::Dispatched {
            reply: "failed",
            runtime_sha256: Some(pin),
        })]
    );
}

#[test]
fn failed_revoked_or_stale_preverification_never_reaches_ocr() {
    let _lock = REVCITY.lock().unwrap();
    let workers = Workers::new();
    let page = Crop::new(2, 2, &[0; 4]).unwrap();
    for case in ["failed", "revoked", "replaced"] {
        let rev = workers.worker("rev", 0o700);
        let grant = rev_grant(&page, &rev, "a".repeat(64));
        let stop = grant.revoker();
        let mut called = false;
        let result = grant.execute::<()>(
            |path, _, _| {
                assert!(!called);
                called = true;
                match case {
                    "failed" => return false,
                    "revoked" => std::thread::scope(|s| {
                        s.spawn(|| stop.revoke());
                    }),
                    _ => fs::write(path, b"replacement").unwrap(),
                }
                true
            },
            |_, _, _, _| panic!("invalid preverification dispatched"),
        );
        assert!(called);
        assert_eq!(result.err(), Some(Abort::Stale));
    }
}

#[test]
fn launcher_drift_during_other_worker_withholds_earlier_candidate() {
    let _lock = REVCITY.lock().unwrap();
    let workers = Workers::new();
    let rev = workers.worker("rev", 0o700);
    let page = Crop::new(2, 2, &[0; 4]).unwrap();
    let input = request(BOTH, &["cursive_line", "print"]);
    let prepared = page.preflight_page(&input).unwrap();
    let map = BTreeMap::from([
        (AppleVision, workers.worker("vision", 0o700)),
        (Revcity, rev.clone()),
    ]);
    let mut calls = Vec::new();
    let result = PageGrant::new(prepared, map, Some("a".repeat(64)))
        .unwrap()
        .execute(
            |_, _, _| true,
            |engine, _, _, dispatch| {
                calls.push(engine);
                let reply = dispatch.authorized(|| "candidate")?;
                if engine == AppleVision {
                    fs::write(&rev, b"changed launcher").unwrap();
                }
                Ok(reply)
            },
        );
    assert_eq!(calls, [Revcity, AppleVision]);
    assert_eq!(result.err(), Some(Abort::Stale));
}

#[test]
fn revocation_before_dispatch_or_after_ocr_withholds_report() {
    let _lock = REVCITY.lock().unwrap();
    let workers = Workers::new();
    let rev = workers.worker("rev", 0o700);
    let page = Crop::new(2, 2, &[0; 4]).unwrap();
    for (when, expected_checks) in [("before", 0), ("ocr", 1), ("postverify", 2), ("after", 2)] {
        let grant = rev_grant(&page, &rev, "a".repeat(64));
        let handle = grant.revoker();
        let other = handle.clone();
        let checks = Cell::new(0);
        if when == "before" {
            other.revoke();
        }
        let result = grant.execute(
            |_, _, dispatch| {
                assert!(!dispatch.revoked());
                checks.set(checks.get() + 1);
                if when == "postverify" && checks.get() == 2 {
                    other.revoke();
                }
                true
            },
            |_, _, _, dispatch| {
                assert_ne!(when, "before", "recognition started after revocation");
                let reply = dispatch.authorized(|| "candidate")?;
                if when == "ocr" {
                    other.revoke();
                    assert!(dispatch.revoked());
                    assert_eq!(
                        dispatch.authorized::<()>(|| unreachable!()),
                        Err(Abort::Stale)
                    );
                }
                Ok(reply)
            },
        );
        assert_eq!(checks.get(), expected_checks, "revoke at {when}");
        if when == "after" {
            assert!(result.is_ok());
            assert!(!handle.revoked());
            other.revoke();
        } else {
            assert_eq!(result.err(), Some(Abort::Stale));
        }
        assert!(handle.revoked());
    }
}

#[test]
fn busy_revcity_is_unavailable_and_failed_postverify_releases_gate() {
    let _lock = REVCITY.lock().unwrap();
    let workers = Workers::new();
    let rev = workers.worker("rev", 0o700);
    let page = Crop::new(2, 2, &[0; 4]).unwrap();
    let grant = || rev_grant(&page, &rev, "a".repeat(64));
    let mut nested = Some(grant());
    let checks = Cell::new(0);
    let result = grant().execute(
        |_, _, _| {
            checks.set(checks.get() + 1);
            checks.get() == 1
        },
        |_, _, _, dispatch| {
            let busy = nested
                .take()
                .unwrap()
                .execute::<()>(|_, _, _| unreachable!(), |_, _, _, _| unreachable!())?;
            assert_eq!(
                busy.execution.outcomes()[0],
                [Outcome::Attempted(Attempt::Unavailable)]
            );
            dispatch.authorized(|| "withheld")
        },
    );
    assert_eq!(checks.get(), 2);
    assert_eq!(result.err(), Some(Abort::Stale));

    let next = grant()
        .execute(|_, _, _| true, |_, _, _, d| d.authorized(|| 42))
        .unwrap();
    assert!(matches!(
        next.execution.outcomes()[0].as_slice(),
        [Outcome::Attempted(Attempt::Dispatched { reply: 42, .. })]
    ));
}
