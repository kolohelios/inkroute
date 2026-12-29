#![cfg(feature = "local-recognition")]

use serde::Deserialize;
use serde_json::{json, Value};
use std::env;
use std::fs::{self, File};
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};

// Standalone, std-only worker exercising the real executable boundary. Keeping
// it here avoids installing a fixture or relying on a shell/PATH in the worker.
const WORKER: &str = r##"
use std::{env, fs, io::{self, Read}, path::Path, process, thread, time::Duration};

fn main() {
    let mut args = env::args_os();
    let executable = args.next().unwrap();
    fs::write(Path::new(&executable).with_file_name("started"), b"").unwrap();
    assert_eq!(args.next().unwrap(), "--inkroute-worker-v1");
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

fn recognize(worker: &Path, args: &[&str]) -> Command {
    let executable = env::var_os("INKROUTE_RECOGNIZE_TEST_BIN")
        .unwrap_or_else(|| env!("CARGO_BIN_EXE_inkroute-recognize").into());
    let mut command = Command::new(executable);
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
