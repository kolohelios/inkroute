#![cfg(feature = "local-recognition")]

use inkroute::{
    authorization::{Attempt, PageGrant},
    execution::{Abort, Outcome},
    plan::Engine::AppleVision,
    Crop, Failure,
};
use rustix::fs::{open, Mode, OFlags};
use serde_json::json;
use std::{
    collections::BTreeMap,
    env,
    fs::{self, File},
    io::{ErrorKind, Read},
    os::unix::fs::{symlink, DirBuilderExt, PermissionsExt},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicUsize, Ordering},
        mpsc, LazyLock, Mutex, MutexGuard,
    },
    thread,
    time::{Duration, Instant},
};

const WAIT: Duration = Duration::from_secs(5);
const LEFT: [u16; 4] = [0, 0, 5000, 10_000];
const RIGHT: [u16; 4] = [5000, 0, 5000, 10_000];
const FULL: [u16; 4] = [0, 0, 10_000, 10_000];
static PAGE: LazyLock<Crop<'static>> = LazyLock::new(|| Crop::new(2, 2, &[7, 64, 9, 231]).unwrap());

// A concurrent fork can temporarily inherit another test's open script writer
// before exec closes it. Linux can then reject the fixture launch (ETXTBSY),
// testing spawn failure rather than the verifier or signal under test. Serialize
// fixture lifetimes, not the threads exercising cancellation within a test.
struct Scratch(PathBuf, #[allow(dead_code)] MutexGuard<'static, ()>);

impl Scratch {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        static FIXTURES: Mutex<()> = Mutex::new(());
        let guard = FIXTURES.lock().unwrap_or_else(|err| err.into_inner());
        let temp = env::temp_dir().canonicalize().unwrap();
        loop {
            let id = NEXT.fetch_add(1, Ordering::Relaxed);
            let path = temp.join(format!("inkroute-supervision-{}-{id}", std::process::id()));
            match fs::DirBuilder::new().mode(0o700).create(&path) {
                Ok(()) => return Self(path, guard),
                Err(error) if error.kind() == ErrorKind::AlreadyExists => continue,
                Err(error) => panic!("create {}: {error}", path.display()),
            }
        }
    }

    fn worker(&self, body: &str) -> PathBuf {
        let path = self.0.join("synthetic worker");
        fs::write(
            &path,
            format!(
                r#"#!/bin/sh
set -eu
root=${{0%/*}}
printf 'attempt\n' >> "$root/attempts"
[ "$#" -eq 1 ] && [ "$1" = --inkroute-worker-v1 ] || exit 99
{body}
"#
            ),
        )
        .unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o700)).unwrap();
        path
    }

    fn link_tool(&self, name: &str) {
        // Workers have no inherited PATH. Resolve coreutils on the host so
        // they also work in Nix sandboxes without /bin/cat or /bin/sleep.
        let path = env::var_os("PATH").unwrap_or_default();
        let tool = env::split_paths(&path)
            .filter(|dir| dir.is_absolute())
            .map(|dir| dir.join(name))
            .find(|path| {
                path.metadata()
                    .is_ok_and(|meta| meta.is_file() && meta.permissions().mode() & 0o111 != 0)
            })
            .unwrap_or_else(|| panic!("missing host tool: {name}"));
        symlink(tool, self.0.join(name)).unwrap();
    }

    fn assert_attempts(&self, count: usize) {
        assert_eq!(
            fs::read(self.0.join("attempts")).unwrap(),
            b"attempt\n".repeat(count)
        );
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn recognizer() -> PathBuf {
    env::var_os("INKROUTE_RECOGNIZE_TEST_BIN")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_BIN_EXE_inkroute-recognize")))
        .canonicalize()
        .expect("locate the real inkroute-recognize executable")
}

fn grant(worker: &Path, boxes: &[[u16; 4]]) -> PageGrant<'static> {
    let regions: Vec<_> = boxes
        .iter()
        .enumerate()
        .map(|(i, bbox)| json!({"id": format!("r{i}"), "kind": "print", "bbox": bbox}))
        .collect();
    let request = json!({"version": 1, "page": 1, "available": [AppleVision], "regions": regions});
    let prepared = PAGE.preflight_page(request.to_string().as_bytes()).unwrap();
    PageGrant::new(
        prepared,
        BTreeMap::from([(AppleVision, worker.into())]),
        None,
    )
    .unwrap()
}

#[test]
fn dispatches_padded_crop_and_preserves_text() {
    let scratch = Scratch::new();
    scratch.link_tool("cat");
    let worker = scratch.worker(
        r#""$root/cat" > "$root/frame"
printf '%s\n' '{"version":1,"text":"  É\n\"ink\"  "}'"#,
    );
    let report = grant(&worker, &[RIGHT])
        .execute_local(&recognizer(), None)
        .unwrap();
    assert_eq!(
        report.execution.outcomes(),
        [vec![Outcome::Attempted(Attempt::Dispatched {
            reply: Ok(Some("  É\n\"ink\"  ".into())),
            runtime_sha256: None,
        })]]
    );
    scratch.assert_attempts(1);

    let mut expected = b"INK1\0\0\0\x19\0\0\0\x1a".to_vec();
    expected.extend([255; 25 * 26]);
    expected[12 + 12 * 25 + 12] = 64;
    expected[12 + 13 * 25 + 12] = 231;
    assert_eq!(fs::read(scratch.0.join("frame")).unwrap(), expected);
}

#[test]
fn reports_failed_worker_without_retrying() {
    let scratch = Scratch::new();
    let worker = scratch.worker("exit 1");
    let report = grant(&worker, &[RIGHT])
        .execute_local(&recognizer(), None)
        .unwrap();
    assert_eq!(
        report.execution.outcomes(),
        [vec![Outcome::Attempted(Attempt::Dispatched {
            reply: Err(Failure::Failed),
            runtime_sha256: None,
        })]]
    );
    scratch.assert_attempts(1);
}

fn script(path: &Path, body: &str) {
    fs::write(
        path,
        format!("#!/bin/sh\nset -eu\nroot=${{0%/*}}\n{body}\n"),
    )
    .unwrap();
    fs::set_permissions(path, fs::Permissions::from_mode(0o700)).unwrap();
}

#[test]
fn revcity_requires_two_silent_checks_from_outside_the_runtime() {
    use inkroute::plan::Engine::Revcity;
    let scratch = Scratch::new();
    scratch.link_tool("cat");
    let root = &scratch.0;
    let python = root.join("host python");
    let verifier = root.join("runtime_pin.py");
    let runtime = root.join("runtime");
    fs::create_dir(&runtime).unwrap();
    let worker = runtime.join("inkroute-revcity");
    let events = root.join("events");
    script(
        &worker,
        r#""$root/../cat" > /dev/null
printf W >> "$root/../events"
printf '%s\n' '{"version":1,"text":"alternative"}'"#,
    );
    // Simulate the host interpreter, not the runtime venv. The file at $2
    // controls the synthetic result; neither program reads a real installation.
    script(
        &python,
        r#"[ "$#" = 5 ] && [ "$1" = -IB ] && [ "$2" = "$root/runtime_pin.py" ] || exit 7
[ "$3" = verify ] && [ "$4" = "$root/runtime" ] && [ "$PWD" = / ] || exit 8
[ "$5" = aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa ] || exit 9
if read -r input; then exit 10; fi
printf V >> "$root/events"
read -r mode < "$2"
case "$mode" in
    noisy) printf x ;;
    fail) exit 3 ;;
    post) read -r trace < "$root/events" || :; [ "$trace" != VWV ] || exit 3 ;;
esac"#,
    );
    let input = json!({"version":1,"page":1,"available":[Revcity],"regions":[{"id":"line","kind":"cursive_line","bbox":FULL}]}).to_string();
    let grant = || {
        PageGrant::new(
            PAGE.preflight_page(input.as_bytes()).unwrap(),
            BTreeMap::from([(Revcity, worker.clone())]),
            Some("A".repeat(64)),
        )
        .unwrap()
    };
    assert_eq!(
        grant().execute_local(&recognizer(), None).unwrap_err(),
        Abort::InvalidPlan
    );
    for (mode, trace) in [
        ("noisy", "V"),
        ("fail", "V"),
        ("post", "VWV"),
        ("ok", "VWV"),
    ] {
        fs::write(&events, b"").unwrap();
        fs::write(&verifier, format!("{mode}\n")).unwrap();
        let result = grant().execute_local(&recognizer(), Some((&python, &verifier)));
        assert_eq!(fs::read_to_string(&events).unwrap(), trace, "{mode}");
        if mode == "ok" {
            assert_eq!(
                result.unwrap().execution.outcomes()[0],
                [Outcome::Attempted(Attempt::Dispatched {
                    reply: Ok(Some("alternative".into())),
                    runtime_sha256: Some("a".repeat(64)),
                })]
            );
        } else {
            assert_eq!(result.unwrap_err(), Abort::Stale);
        }
    }
    // Keep both live RevCity tests in the same harness slot: the process-wide
    // nonblocking gate deliberately refuses concurrent attempts.
    evidence_grant(&scratch, &worker, &python, &verifier);
}

fn evidence_grant(scratch: &Scratch, worker: &Path, python: &Path, verifier: &Path) {
    use inkroute::authorization::{EvidenceGrant, RevCity};
    let runtime = || RevCity {
        worker: worker.into(),
        pin: "A".repeat(64),
        python: python.into(),
        verifier: verifier.into(),
    };
    let line = || Crop::new(2, 1, &[17, 73]).unwrap();
    let grant = || EvidenceGrant::new(line(), runtime()).unwrap();
    let invalid = RevCity {
        pin: "x".repeat(64),
        ..runtime()
    };
    assert!(matches!(
        EvidenceGrant::new(line(), invalid),
        Err(Failure::Unavailable)
    ));
    let wide = Crop::new(17, 1, &[0; 17]).unwrap();
    assert!(matches!(
        EvidenceGrant::new(wide, runtime()),
        Err(Failure::InvalidCrop)
    ));
    let revoked = grant();
    revoked.revoker().revoke();
    assert_eq!(revoked.execute_local().unwrap_err(), Failure::Cancelled);
    let events = scratch.0.join("events");
    let frame = scratch.0.join("input");
    script(
        worker,
        r#"[ "$#" = 1 ] && [ "$1" = --inkroute-revcity-evidence-v1 ] || exit 9
"$root/../cat" > "$root/../input"
printf W >> "$root/../events"
read -r mode < "$root/../runtime_pin.py"
case "$mode" in
    legacy) printf '%s' '{"version":1,"text":"wrong protocol"}' ;;
    fail_worker) exit 4 ;;
    *) printf 'CTC1\000\001x\000\001\002\000\000\000\000\000\000\000\000\000\000\000\170\077\200\000\000' ;;
esac"#,
    );
    for (mode, error, trace) in [
        ("fail", Some(Failure::Unavailable), "V"),
        ("post", Some(Failure::Unavailable), "VWV"),
        ("legacy", Some(Failure::Malformed), "VWV"),
        ("fail_worker", Some(Failure::Failed), "VWV"),
        ("ok", None, "VWV"),
    ] {
        fs::write(&events, b"").unwrap();
        fs::write(verifier, format!("{mode}\n")).unwrap();
        let result = grant().execute_local();
        assert_eq!(fs::read_to_string(&events).unwrap(), trace, "{mode}");
        if let Some(expected) = error {
            assert_eq!(result.unwrap_err(), expected);
        } else {
            let evidence = result.unwrap();
            assert_eq!(fs::read(&frame).unwrap(), b"INK1\0\0\0\x02\0\0\0\x01\x11I");
            assert_eq!(evidence.text, "x");
            assert_eq!(evidence.runtime_sha256, "a".repeat(64));
            assert_eq!(evidence.crop_sha256.len(), 64);
            assert!(evidence.review_required && !evidence.calibrated);
            assert_eq!(
                evidence.alternatives.unwrap().words[0].candidates[0].text,
                "x"
            );
        }
    }
}

#[test]
fn full_duplex_transport_limits_and_incomplete_delivery() {
    let scratch = Scratch::new();
    scratch.link_tool("cat");
    let stub = scratch.0.join("cli");
    let worker = scratch.worker("exit 99");
    let pixels = vec![1; 1024 * 1024];
    let page = Crop::new(1024, 1024, &pixels).unwrap();
    let input = json!({"version":1,"page":1,"available":[AppleVision],"regions":[{"id":"r","kind":"print","bbox":FULL}]}).to_string();
    let run = || {
        let prepared = page.preflight_page(input.as_bytes()).unwrap();
        let grant = PageGrant::new(
            prepared,
            BTreeMap::from([(AppleVision, worker.clone())]),
            None,
        )
        .unwrap();
        let report = grant.execute_local(&stub, None).unwrap();
        let Outcome::Attempted(Attempt::Dispatched { reply, .. }) =
            &report.execution.outcomes()[0][0]
        else {
            panic!("not dispatched")
        };
        assert!(!scratch.0.join("attempts").exists());
        reply.is_ok()
    };
    // Fill stdout before reading the large frame. Require exact EOF and exit.
    let file = scratch.0.join("reply");
    let mut bytes = br#"{"version":1,"status":"no_text","text":null}"#.to_vec();
    bytes.resize(64 * 1024 + 128, b' ');
    fs::write(&file, &bytes).unwrap();
    script(
        &stub,
        r#""$root/cat" "$root/reply"
"$root/cat" > /dev/null"#,
    );
    assert!(run());
    bytes.push(b' ');
    fs::write(&file, &bytes).unwrap();
    assert!(!run());
    // Reply without consuming the frame. Closing stdin before printf can
    // let the host see EPIPE and drop stdout, killing the stub with SIGPIPE
    // and testing signalled termination instead of incomplete delivery.
    script(
        &stub,
        r#"printf '%s' '{"version":1,"status":"no_text","text":null}'
exec 0<&-"#,
    );
    assert!(!run());
}

#[test]
fn signalled_recognizer_withholds_the_page() {
    let scratch = Scratch::new();
    let worker = scratch.worker("exit 99");
    let stub = scratch.0.join("cli");
    script(&stub, "kill -KILL $$");
    let grant = grant(&worker, &[LEFT, RIGHT]);
    assert_eq!(grant.execute_local(&stub, None).unwrap_err(), Abort::Stale);
}

fn wait_for(what: &str, mut ready: impl FnMut() -> bool) {
    let start = Instant::now();
    while !ready() {
        assert!(start.elapsed() < WAIT, "timed out waiting for {what}");
        thread::sleep(Duration::from_millis(10));
    }
}

#[test]
fn revoking_live_worker_discards_page_and_stops_dispatch() {
    let scratch = Scratch::new();
    scratch.link_tool("sleep");
    scratch.link_tool("cat");
    let fifo = scratch.0.join("live");
    assert!(std::process::Command::new("mkfifo")
        .arg(&fifo)
        .status()
        .unwrap()
        .success());
    let mut live = File::from(
        open(
            &fifo,
            OFlags::RDONLY | OFlags::NONBLOCK | OFlags::CLOEXEC,
            Mode::empty(),
        )
        .unwrap(),
    );
    let worker = scratch.worker(
        r#""$root/cat" > /dev/null
if [ ! -f "$root/first" ]; then
    : > "$root/first"
    printf '%s\n' '{"version":1,"text":"prior candidate"}'
    exit 0
fi
exec 2> "$root/live"
printf R >&2
exec "$root/sleep" 15"#,
    );
    let grant = grant(&worker, &[LEFT, RIGHT, FULL]);
    let revoke = grant.revoker();
    let recognizer = recognizer();
    let (send, result) = mpsc::channel();
    let execution = thread::spawn(move || {
        let _ = send.send(grant.execute_local(&recognizer, None));
    });

    // The readiness byte is written through the very descriptor kept open
    // by the blocking worker. EOF after cancellation proves it was closed.
    let mut marker = [0];
    wait_for("worker readiness byte", || match live.read(&mut marker) {
        Ok(0) => false, // No writer has opened the FIFO yet.
        Ok(1) => true,
        Err(error) if error.kind() == ErrorKind::WouldBlock => false,
        result => panic!("read readiness byte: {result:?}"),
    });
    assert_eq!(marker, *b"R");
    assert_eq!(
        live.read(&mut marker).unwrap_err().kind(),
        ErrorKind::WouldBlock
    );
    revoke.revoke();
    assert_eq!(
        result
            .recv_timeout(WAIT)
            .expect("cancelled page")
            .unwrap_err(),
        Abort::Stale
    );
    execution.join().unwrap();
    wait_for("worker to close its FIFO", || {
        match live.read(&mut marker) {
            Ok(0) => true,
            Err(error) if error.kind() == ErrorKind::WouldBlock => false,
            result => panic!("expected worker EOF: {result:?}"),
        }
    });
    scratch.assert_attempts(2);
}
