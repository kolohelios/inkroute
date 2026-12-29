#![cfg(feature = "local-recognition")]

use rustix::event::{poll, PollFd, PollFlags, Timespec};
use serde::Deserialize;
use serde_json::{json, Value};
use std::env;
use std::ffi::OsString;
use std::fs::{self, File, TryLockError};
use std::io::{ErrorKind, Read, Write};
use std::os::fd::OwnedFd;
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus, Output, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::thread;
use std::time::{Duration, Instant};

// Standalone, std-only worker exercising the real executable boundary. Keeping
// it here avoids installing a fixture or relying on a shell/PATH in the worker.
const WORKER: &str = r##"
use std::{env, fs, io::{self, Read}, path::Path, process, thread, time::Duration};

fn main() {
    let mut args = env::args_os();
    let executable = args.next().unwrap();
    let mode = args.next().unwrap();
    let path = Path::new(&executable);
    if mode == "--hold-group-lock" {
        let lock = fs::File::create(path.with_file_name("active.lock")).unwrap();
        lock.lock().unwrap();
        let ready = path.with_file_name("ready.tmp");
        fs::write(&ready, env::var("INKROUTE_SCRATCH").unwrap_or_default()).unwrap();
        fs::rename(ready, path.with_file_name("ready")).unwrap();
        thread::sleep(Duration::from_secs(15));
        fs::write(path.with_file_name("finished"), b"").unwrap();
        return;
    }
    fs::write(path.with_file_name("started"), b"").unwrap();
    assert_eq!(mode, "--inkroute-worker-v1");
    assert!(args.next().is_none());
    assert!(env::var_os("INKROUTE_TEST_SECRET").is_none());
    assert_eq!(env::current_dir().unwrap(), Path::new("/"));

    let mut frame = Vec::new();
    io::stdin().read_to_end(&mut frame).unwrap();
    assert_eq!(frame.len(), 14);
    assert_eq!(&frame[..12], b"INK1\0\0\0\x02\0\0\0\x01");
    assert_eq!(frame[13], 255);
    eprintln!("synthetic worker diagnostic");
    match frame[12] {
        0 => println!("{}", r#"{"version":1,"text":"  É\n\"ink\"  "}"#),
        1 => println!("{}", r#"{"version":1,"text":""}"#),
        2 => println!("not JSON"),
        3 => process::exit(3),
        4 => process::exit(4),
        5 => {
            println!("{}", r#"{"version":1,"text":"must not escape"}"#);
            process::exit(1);
        }
        6 => {
            // Finite fallback: a transport without deadlines still finishes
            // the test, but the completion marker and reply expose the bug.
            thread::sleep(Duration::from_secs(3));
            fs::write(Path::new(&executable).with_file_name("finished"), b"").unwrap();
            println!("{}", r#"{"version":1,"text":"too late"}"#);
        }
        7 => {
            println!("{}", r#"{"version":1,"text":"must not escape"}"#);
            // A descendant, not just the leader, must stop holding the lock.
            assert!(process::Command::new(&executable)
                .arg("--hold-group-lock").status().unwrap().success());
        }
        _ => unreachable!(),
    }
}
"##;

struct Scratch(PathBuf);

impl Scratch {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let temp = env::temp_dir().canonicalize().unwrap();
        loop {
            let id = NEXT.fetch_add(1, Ordering::Relaxed);
            let path = temp.join(format!("inkroute-recognition-{}-{id}", std::process::id()));
            match fs::create_dir(&path) {
                Ok(()) => return Self(path),
                Err(error) if error.kind() == ErrorKind::AlreadyExists => continue,
                Err(error) => panic!("could not create {}: {error}", path.display()),
            }
        }
    }

    fn worker(&self) -> PathBuf {
        let source = self.0.join("fake_worker.rs");
        let executable = self.0.join("fake worker");
        fs::write(&source, WORKER).unwrap();
        let rustc = env::var_os("RUSTC").unwrap_or_else(|| "rustc".into());
        let output = Command::new(rustc)
            .arg("--edition=2021")
            .arg(source)
            .arg("-o")
            .arg(&executable)
            .output()
            .expect("run rustc for synthetic worker");
        assert!(
            output.status.success(),
            "compile synthetic worker: {output:?}"
        );
        executable
    }

    fn run(&self, worker: &Path, args: &[&str], pixels: &[u8]) -> Output {
        let input = self.0.join("pixels");
        fs::write(&input, pixels).unwrap();
        recognize(worker, args)
            .stdin(File::open(input).unwrap())
            .output()
            .expect("run recognition CLI")
    }
}

fn recognize_bin() -> OsString {
    env::var_os("INKROUTE_RECOGNIZE_TEST_BIN")
        .unwrap_or_else(|| env!("CARGO_BIN_EXE_inkroute-recognize").into())
}

fn recognize(worker: &Path, args: &[&str]) -> Command {
    let mut command = Command::new(recognize_bin());
    command
        .args(args)
        .arg("--worker")
        .arg(worker)
        .env("INKROUTE_TEST_SECRET", "synthetic");
    command
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[derive(Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Reply {
    version: u32,
    status: String,
    text: Value,
}

fn assert_outcome(output: Output, status: &str, text: Option<&str>) {
    assert_eq!(output.status.code(), Some(0), "{status}: {output:?}");
    assert!(output.stderr.is_empty(), "{status}: {output:?}");
    let stdout = &output.stdout;
    assert_eq!(stdout.last(), Some(&b'\n'), "{status}: {output:?}");
    assert_eq!(stdout.iter().filter(|&&byte| byte == b'\n').count(), 1);
    assert_eq!(
        stdout.iter().find(|byte| !byte.is_ascii_whitespace()),
        Some(&b'{'),
        "{status}: {output:?}"
    );
    let actual: Reply = serde_json::from_slice(stdout).expect("one JSON object");
    assert_eq!(
        actual,
        Reply {
            version: 1,
            status: status.into(),
            text: json!(text)
        }
    );
}

const DIMENSIONS: &[&str] = &["--width", "2", "--height", "1"];
const DISCONNECT_FLAG: &str = "--cancel-on-disconnect";
const TEST_WAIT: Duration = Duration::from_secs(5);

fn wait_until(what: &str, mut condition: impl FnMut() -> bool) {
    let start = Instant::now();
    while !condition() {
        assert!(start.elapsed() < TEST_WAIT, "timed out waiting for {what}");
        thread::sleep(Duration::from_millis(10));
    }
}

struct TestChild(Child);

impl TestChild {
    fn wait(&mut self) -> ExitStatus {
        wait_until("CLI exit", || self.0.try_wait().unwrap().is_some());
        self.0.wait().unwrap()
    }

    fn output(mut self) -> Output {
        let status = self.wait();
        let mut stdout = Vec::new();
        let mut stderr = Vec::new();
        self.0
            .stdout
            .take()
            .unwrap()
            .read_to_end(&mut stdout)
            .unwrap();
        self.0
            .stderr
            .take()
            .unwrap()
            .read_to_end(&mut stderr)
            .unwrap();
        Output {
            status,
            stdout,
            stderr,
        }
    }
}

impl Drop for TestChild {
    fn drop(&mut self) {
        // Only ever signal our unreaped, direct child via its owned handle.
        if matches!(self.0.try_wait(), Ok(None)) {
            let _ = self.0.kill();
            let _ = self.0.wait();
        }
    }
}

#[test]
fn requires_the_actual_parent_when_requested() {
    let scratch = Scratch::new();
    let worker = scratch.worker();
    let our_pid = std::process::id();
    let wrong_pid = if our_pid == 2 { "3" } else { "2" };
    let run = |pid, input| {
        TestChild(
            recognize(&worker, DIMENSIONS)
                .args(["--parent-pid", pid])
                .stdin(input)
                .stdout(Stdio::piped())
                .stderr(Stdio::piped())
                .spawn()
                .unwrap(),
        )
        .output()
    };
    // Leave the input pipe open: refusal must precede even a read of stdin.
    let wrong = run(wrong_pid, Stdio::piped());
    assert_rejected(&wrong, 2, "mismatched direct parent");
    assert_eq!(wrong.stderr, b"inkroute-recognize: invalid_parent\n");
    assert!(!scratch.0.join("started").exists());

    let input = scratch.0.join("pixels");
    fs::write(&input, [0, 255]).unwrap();
    let live = run(
        &our_pid.to_string(),
        Stdio::from(File::open(input).unwrap()),
    );
    assert_outcome(live, "text", Some("  É\n\"ink\"  "));
}

fn intermediary(
    scratch: &Scratch,
    worker: &Path,
    width: &str,
    input: Stdio,
) -> (TestChild, UnixStream) {
    let (output, capture) = UnixStream::pair().unwrap();
    output.set_read_timeout(Some(TEST_WAIT)).unwrap();
    let parent = Command::new("sh")
        .args([
            "-c",
            r#"exec 3<&0
"$1" --parent-pid "$$" --width "$3" --height 1 --worker "$2" --timeout-ms 20000 <&3 3<&- &
wait "$!""#,
            "synthetic-parent",
        ])
        .arg(recognize_bin())
        .arg(worker)
        .arg(width)
        .env("TMPDIR", &scratch.0)
        .stdin(input)
        .stdout(OwnedFd::from(capture))
        .stderr(File::create(scratch.0.join("stderr")).unwrap())
        .spawn()
        .unwrap();
    (TestChild(parent), output)
}

fn assert_parent_loss(scratch: &Scratch, mut parent: TestChild, mut output: UnixStream) {
    assert!(
        parent.0.try_wait().unwrap().is_none(),
        "parent already exited"
    );
    parent.0.kill().unwrap();
    wait_until("synthetic parent exit", || {
        parent.0.try_wait().unwrap().is_some()
    });
    let mut stdout = Vec::new();
    output
        .read_to_end(&mut stdout)
        .expect("CLI closed stdout after parent loss");
    assert!(stdout.is_empty(), "stdout after parent loss: {stdout:?}");
    assert_eq!(
        fs::read(scratch.0.join("stderr")).unwrap(),
        b"inkroute-recognize: parent_lost\n"
    );
}

fn assert_active_worker_cleanup(scratch: &Scratch, cancel: impl FnOnce()) {
    let ready = scratch.0.join("ready");
    wait_until("active worker", || ready.exists());
    let lock = File::options()
        .read(true)
        .write(true)
        .open(scratch.0.join("active.lock"))
        .unwrap();
    assert!(matches!(lock.try_lock(), Err(TryLockError::WouldBlock)));
    #[cfg(target_os = "macos")]
    let worker_scratch = {
        let path = PathBuf::from(fs::read_to_string(ready).unwrap());
        assert!(path.starts_with(&scratch.0) && path.is_dir());
        path
    };

    cancel();
    wait_until("worker group helper to release its lock", || {
        match lock.try_lock() {
            Ok(()) => true,
            Err(TryLockError::WouldBlock) => false,
            Err(error) => panic!("test lock: {error}"),
        }
    });
    assert!(!scratch.0.join("finished").exists());
    #[cfg(target_os = "macos")]
    assert!(
        !worker_scratch.exists(),
        "worker scratch survived cancellation"
    );
}

#[test]
fn lost_parent_cancels_active_worker() {
    let scratch = Scratch::new();
    let worker = scratch.worker();
    let input = scratch.0.join("pixels");
    fs::write(&input, [7, 255]).unwrap();
    let (parent, output) = intermediary(&scratch, &worker, "2", File::open(input).unwrap().into());
    assert_active_worker_cleanup(&scratch, || assert_parent_loss(&scratch, parent, output));
}

#[test]
fn lost_parent_cancels_stalled_stdin() {
    let scratch = Scratch::new();
    let worker = scratch.worker();
    let (mut input, reader) = UnixStream::pair().unwrap();
    input.set_write_timeout(Some(TEST_WAIT)).unwrap();
    let (parent, output) = intermediary(&scratch, &worker, "4194304", OwnedFd::from(reader).into());
    // More than the socket can buffer unaided, so the CLI must have started
    // reading. Withhold EOF, keeping the CLI blocked after the final pixel.
    input.write_all(&vec![0; 4 * 1024 * 1024]).unwrap();
    assert_parent_loss(&scratch, parent, output);
    assert!(!scratch.0.join("started").exists());
    drop(input);
}

fn disconnect_command(scratch: &Scratch, worker: &Path, dimensions: &[&str]) -> Command {
    let mut command = recognize(worker, dimensions);
    command
        .args(["--parent-pid", &std::process::id().to_string()])
        .args(["--timeout-ms", "20000", DISCONNECT_FLAG])
        .env("TMPDIR", &scratch.0)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    command
}

fn assert_disconnect(mut cli: TestChild) {
    assert!(cli.0.try_wait().unwrap().is_none(), "CLI already exited");
    let stdout = cli.0.stdout.take().unwrap();
    let mut fds = [PollFd::new(&stdout, PollFlags::IN)];
    assert_eq!(
        poll(&mut fds, Some(&Timespec::default())).unwrap(),
        0,
        "CLI stdout was readable before disconnect"
    );
    // This test process is the CLI's actual parent and stays alive throughout.
    drop(stdout);
    assert_eq!(cli.wait().code(), Some(1));
    let mut stderr = Vec::new();
    cli.0
        .stderr
        .take()
        .unwrap()
        .read_to_end(&mut stderr)
        .unwrap();
    assert_eq!(stderr, b"inkroute-recognize: disconnected\n");
}

#[test]
fn closed_stdout_cancels_active_worker_with_live_parent() {
    let scratch = Scratch::new();
    let worker = scratch.worker();
    let input = scratch.0.join("pixels");
    fs::write(&input, [7, 255]).unwrap();
    let cli = TestChild(
        disconnect_command(&scratch, &worker, DIMENSIONS)
            .stdin(File::open(input).unwrap())
            .spawn()
            .unwrap(),
    );
    assert_active_worker_cleanup(&scratch, || assert_disconnect(cli));
}

#[test]
fn closed_stdout_cancels_stalled_stdin_with_live_parent() {
    let scratch = Scratch::new();
    let worker = scratch.worker();
    let (mut input, reader) = UnixStream::pair().unwrap();
    input.set_write_timeout(Some(TEST_WAIT)).unwrap();
    let cli = TestChild(
        disconnect_command(&scratch, &worker, &["--width", "4194304", "--height", "1"])
            .stdin(OwnedFd::from(reader))
            .spawn()
            .unwrap(),
    );
    // Force the CLI to start reading, then leave it waiting for EOF.
    input.write_all(&vec![0; 4 * 1024 * 1024]).unwrap();
    assert_disconnect(cli);
    assert!(!scratch.0.join("started").exists());
    drop(input);
}

#[test]
fn open_stdout_allows_recognition_with_disconnect_flag() {
    let scratch = Scratch::new();
    let worker = scratch.worker();
    let input = scratch.0.join("pixels");
    fs::write(&input, [0, 255]).unwrap();
    let cli = TestChild(
        disconnect_command(&scratch, &worker, DIMENSIONS)
            .stdin(File::open(input).unwrap())
            .spawn()
            .unwrap(),
    );
    assert_outcome(cli.output(), "text", Some("  É\n\"ink\"  "));
}

#[test]
fn rejects_invalid_disconnect_invocations() {
    let scratch = Scratch::new();
    let worker = scratch.worker();
    let pid = std::process::id().to_string();
    let cases: &[(&str, &[&str])] = &[
        ("missing parent", &[DISCONNECT_FLAG]),
        (
            "duplicate disconnect flag",
            &["--parent-pid", &pid, DISCONNECT_FLAG, DISCONNECT_FLAG],
        ),
        (
            "attached value",
            &["--parent-pid", &pid, "--cancel-on-disconnect=true"],
        ),
        (
            "separate value",
            &["--parent-pid", &pid, DISCONNECT_FLAG, "true"],
        ),
    ];
    for &(case, extra) in cases {
        let args = [DIMENSIONS, extra].concat();
        let output = scratch.run(&worker, &args, &[0, 255]);
        assert_rejected(&output, 2, case);
        assert_eq!(output.stderr, b"inkroute-recognize: usage\n", "{case}");
        assert!(!scratch.0.join("started").exists(), "{case}");
    }

    let stdout = scratch.0.join("stdout");
    let output = disconnect_command(&scratch, &worker, DIMENSIONS)
        .stdin(File::open(scratch.0.join("pixels")).unwrap())
        .stdout(File::create(&stdout).unwrap())
        .output()
        .unwrap();
    assert_rejected(&output, 2, "regular file stdout");
    assert_eq!(output.stderr, b"inkroute-recognize: usage\n");
    assert!(fs::read(stdout).unwrap().is_empty());
    assert!(!scratch.0.join("started").exists());
}

#[test]
fn reports_worker_outcomes_on_stdout() {
    let scratch = Scratch::new();
    let worker = scratch.worker();
    for (selector, status, text) in [
        (0, "text", Some("  É\n\"ink\"  ")),
        (1, "no_text", None),
        (2, "malformed", None),
        (3, "unavailable", None),
        (4, "truncated", None),
        (5, "failed", None),
    ] {
        assert_outcome(
            scratch.run(&worker, DIMENSIONS, &[selector, 255]),
            status,
            text,
        );
    }
    let missing = scratch.0.join("absent worker");
    assert_outcome(
        scratch.run(&missing, DIMENSIONS, &[0, 255]),
        "unavailable",
        None,
    );

    let timed = |ms| ["--height", "1", "--timeout-ms", ms, "--width", "2"];
    assert_outcome(
        scratch.run(&worker, &timed("90000"), &[1, 255]),
        "no_text",
        None,
    );
    assert_outcome(
        scratch.run(&worker, &timed("500"), &[6, 255]),
        "timeout",
        None,
    );
    assert!(
        !scratch.0.join("finished").exists(),
        "worker ran past deadline"
    );
}

#[cfg(any(
    all(target_os = "macos", target_arch = "aarch64"),
    all(target_os = "linux", target_arch = "x86_64")
))]
#[test]
fn rejects_executable_text_without_shebang() {
    use std::os::unix::fs::PermissionsExt;

    let scratch = Scratch::new();
    let worker = scratch.0.join("text worker");
    fs::write(&worker, b": > \"${0%/*}/started\"\n").unwrap();
    fs::set_permissions(&worker, fs::Permissions::from_mode(0o700)).unwrap();

    let output = scratch.run(&worker, DIMENSIONS, &[0, 255]);
    assert!(
        !scratch.0.join("started").exists(),
        "executable text without a shebang ran: {output:?}"
    );
    assert_outcome(output, "unavailable", None);
}

fn assert_rejected(output: &Output, code: i32, case: &str) {
    assert_eq!(output.status.code(), Some(code), "{case}: {output:?}");
    assert!(output.stdout.is_empty(), "{case}: {output:?}");
    assert!(!output.stderr.is_empty(), "{case}: missing diagnostic");
}

#[test]
fn rejects_invalid_invocations_and_frames_before_spawning() {
    let scratch = Scratch::new();
    let worker = scratch.worker();
    let started = scratch.0.join("started");
    type Case<'a> = (&'a str, &'a [&'a str], &'a [u8]);
    let cases: &[Case<'_>] = &[
        ("missing height", &["--width", "2"], &[0, 255]),
        ("missing value", &["--width", "2", "--height"], &[0, 255]),
        (
            "duplicate",
            &["--width", "2", "--height", "1", "--width", "2"],
            &[0, 255],
        ),
        ("zero", &["--width", "0", "--height", "1"], &[]),
        ("signed", &["--width", "+2", "--height", "1"], &[0, 255]),
        (
            "not decimal",
            &["--width", "0x2", "--height", "1"],
            &[0, 255],
        ),
        (
            "out of u32 range",
            &["--width", "4294967296", "--height", "1"],
            &[],
        ),
        (
            "overflowing u32 product",
            &["--width", "4294967295", "--height", "4294967295"],
            &[0],
        ),
        (
            "timeout zero",
            &["--width", "2", "--height", "1", "--timeout-ms", "0"],
            &[0, 255],
        ),
        (
            "timeout too high",
            &["--width", "2", "--height", "1", "--timeout-ms", "90001"],
            &[0, 255],
        ),
        (
            "parent pid one",
            &["--width", "2", "--height", "1", "--parent-pid", "1"],
            &[0, 255],
        ),
        ("short frame", DIMENSIONS, &[0]),
        ("trailing byte", DIMENSIONS, &[0, 255, 42]),
    ];
    for &(case, args, pixels) in cases {
        assert_rejected(&scratch.run(&worker, args, pixels), 2, case);
        assert!(!started.exists(), "spawned worker for {case}");
    }

    let oversized = vec![0; 4_194_305];
    let oversized_dimensions = &["--width", "4194305", "--height", "1"];
    assert_rejected(
        &scratch.run(&worker, oversized_dimensions, &oversized),
        2,
        "too many pixels",
    );
    assert!(!started.exists(), "spawned worker for oversized frame");

    assert_rejected(
        &scratch.run(Path::new("relative worker"), DIMENSIONS, &[0, 255]),
        2,
        "relative worker path",
    );

    let unknown = |flag| {
        let args = ["--width", "2", "--height", "1", flag, "synthetic"];
        scratch.run(&worker, &args, &[0, 255])
    };
    let first = unknown("--synthetic-secret-one");
    let second = unknown("--synthetic-secret-two");
    assert_rejected(&first, 2, "unknown flag");
    assert_rejected(&second, 2, "unknown flag");
    assert_eq!(
        first.stderr, second.stderr,
        "diagnostic echoed unknown flag"
    );
    assert!(!started.exists(), "spawned worker for unknown flag");

    // A directory opens successfully but is not readable as a byte stream.
    let directory = File::open(&scratch.0).unwrap();
    let output = recognize(&worker, DIMENSIONS)
        .stdin(Stdio::from(directory))
        .output()
        .unwrap();
    assert_rejected(&output, 1, "stdin read error");
    assert!(!started.exists(), "spawned worker after stdin read error");
}
