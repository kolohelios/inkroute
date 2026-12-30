//! A harness-free test executable doubles as the synthetic worker. It is never installed.
use inkroute::{pixel_bounds, Crop, Failure};
use std::env;
use std::io::{self, Read, Write};
use std::path::Path;
use std::process::{self, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::Duration;

const LIMIT: Duration = Duration::from_secs(5);

fn worker() {
    assert_eq!(env::args().count(), 2);
    assert!(env::var_os("INKROUTE_TEST_SECRET").is_none());
    assert!(env::var_os("TMPDIR").is_none());
    #[cfg(target_os = "macos")]
    assert_eq!(
        env::var("INKROUTE_HOST_PID").unwrap(),
        rustix::process::getppid()
            .unwrap()
            .as_raw_nonzero()
            .to_string()
    );
    #[cfg(not(target_os = "macos"))]
    assert!(env::var_os("INKROUTE_HOST_PID").is_none());
    assert_eq!(env::current_dir().unwrap(), Path::new("/"));
    #[cfg(not(target_os = "macos"))]
    assert!(env::var_os("INKROUTE_SCRATCH").is_none());
    #[cfg(target_os = "macos")]
    let scratch = {
        use std::{fs, os::unix::fs::PermissionsExt, path::PathBuf};

        let path = PathBuf::from(env::var_os("INKROUTE_SCRATCH").unwrap());
        assert!(path.is_absolute());
        assert_eq!(path.canonicalize().unwrap(), path);
        assert_eq!(
            fs::metadata(&path).unwrap().permissions().mode() & 0o7777,
            0o700
        );
        assert!(fs::read_dir(&path).unwrap().next().is_none());
        path
    };
    let mut header = [0; 12];
    let mut input = io::stdin().lock();
    input.read_exact(&mut header).unwrap();
    assert_eq!(&header[..4], b"INK1");
    let width = u32::from_be_bytes(header[4..8].try_into().unwrap());
    let height = u32::from_be_bytes(header[8..].try_into().unwrap());
    if width == 2048 {
        // Leave the writer blocked, or flood the other pipe without draining it.
        if height == 2048 {
            io::stdout().write_all(&[b'x'; 65537]).unwrap();
        }
        thread::sleep(LIMIT);
        return;
    }
    if (width, height) == (26, 25) {
        // Expect only the center pair from the authorized half of each row.
        let mut pixels = Vec::new();
        input.read_to_end(&mut pixels).unwrap();
        let mut expected = vec![255; 26 * 25];
        let start = 12 * 26 + 12;
        expected[start..start + 2].copy_from_slice(&[pixels[start], 73]);
        assert_eq!(pixels, expected);
        match pixels[start] {
            17 => println!(r#"{{"version":1,"text":"  É\n"}}"#),
            31 => process::exit(4),
            _ => unreachable!(),
        }
        return;
    }
    assert_eq!((width, height), (2, 1));
    let mut pixels = Vec::new();
    input.read_to_end(&mut pixels).unwrap();
    assert_eq!(pixels.len(), 2);
    assert_eq!(pixels[1], 255);
    match pixels[0] {
        0 => println!(r#"{{"version":1,"text":"  É\n"}}"#),
        1 => println!(r#"{{"version":1,"text":""}}"#),
        2 => println!(r#"{{"version":1,"text":"x","text":"y"}}"#),
        3 => process::exit(3),
        4 => process::exit(4),
        5 => process::exit(1),
        14 => {
            // A post-exit memory check can fail after a complete worker reply.
            println!(r#"{{"version":1,"text":"must not escape"}}"#);
            process::exit(5);
        }
        6 => println!(r#"[1,"x"]"#),
        7 => println!(r#"{{"version":2,"text":"x"}}"#),
        8 => println!(r#"{{"version":1,"text":"x","extra":1}}"#),
        9 => {
            // A helper that outlives the leader must not keep the read pipe open forever.
            let mut helper = Command::new(env::current_exe().unwrap())
                .arg("--helper")
                .stdin(Stdio::null())
                .spawn()
                .unwrap();
            if helper.try_wait().unwrap().is_some() {
                process::exit(1);
            }
        }
        #[cfg(target_os = "macos")]
        10 | 11 | 13 => {
            use std::{fs, os::unix::fs::symlink};

            fs::create_dir(scratch.join("nested")).unwrap();
            fs::write(scratch.join("nested/canary"), b"synthetic").unwrap();
            symlink(
                scratch.parent().unwrap().join("unrelated"),
                scratch.join("link"),
            )
            .unwrap();
            fs::write(scratch.join("ready"), b"").unwrap();
            if pixels[0] == 11 {
                thread::sleep(2 * LIMIT);
            } else {
                if pixels[0] == 13 {
                    // The helper must not keep the reply pipe open.
                    let mut helper = Command::new(env::current_exe().unwrap())
                        .arg("--helper")
                        .stdin(Stdio::null())
                        .stdout(Stdio::null())
                        .spawn()
                        .unwrap();
                    assert!(helper.try_wait().unwrap().is_none());
                }
                println!("{}", serde_json::json!({"version": 1, "text": scratch}));
            }
        }
        #[cfg(target_os = "macos")]
        12 => {
            // A non-directory at the scratch path makes recursive removal fail
            // even when the test runs as root. Only the private fixture is used.
            std::fs::remove_dir(&scratch).unwrap();
            std::fs::write(&scratch, b"synthetic obstruction").unwrap();
            println!(r#"{{"version":1,"text":"must not escape"}}"#);
        }
        _ => unreachable!(),
    }
}

#[cfg(target_os = "macos")]
fn scratch_lifecycle(exe: &Path) {
    use std::{
        fs,
        os::unix::fs::{symlink, DirBuilderExt},
        path::PathBuf,
        time::{Instant, SystemTime, UNIX_EPOCH},
    };

    struct Fixture(PathBuf);
    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }
    let nonce = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let root = env::temp_dir()
        .canonicalize()
        .unwrap()
        .join(format!("inkroute-test-{}-{nonce}", process::id()));
    fs::DirBuilder::new().mode(0o700).create(&root).unwrap();
    let fixture = Fixture(root);
    let root = &fixture.0;
    let unrelated = root.join("unrelated");
    fs::create_dir(&unrelated).unwrap();
    fs::write(unrelated.join("canary"), b"keep").unwrap();
    let alias = root.join("alias");
    symlink(root, &alias).unwrap();
    env::set_var("TMPDIR", &alias);
    env::set_var("INKROUTE_SCRATCH", &unrelated);

    let cancel = AtomicBool::new(false);
    let success = |code| {
        let path: PathBuf = Crop::new(2, 1, &[code, 255])
            .unwrap()
            .recognize(exe, LIMIT, &cancel)
            .unwrap()
            .unwrap()
            .into();
        assert_eq!(path.parent().unwrap(), root);
        assert!(!path.exists());
        path
    };
    let first = success(10);
    assert_ne!(success(13), first);

    for (timeout, expected) in [
        (Duration::from_secs(2), Failure::Timeout),
        (LIMIT, Failure::Cancelled),
    ] {
        thread::scope(|scope| {
            let run = scope.spawn(|| {
                Crop::new(2, 1, &[11, 255])
                    .unwrap()
                    .recognize(exe, timeout, &cancel)
            });
            let start = Instant::now();
            let path = loop {
                let ready = fs::read_dir(root)
                    .unwrap()
                    .map(|entry| entry.unwrap().path())
                    .find(|path| path.join("ready").is_file());
                if let Some(path) = ready {
                    break path;
                }
                assert!(start.elapsed() < timeout, "worker did not populate scratch");
                thread::sleep(Duration::from_millis(2));
            };
            assert_ne!(path, first);
            if expected == Failure::Cancelled {
                assert_ne!(success(10), path);
                assert_eq!(fs::read(path.join("nested/canary")).unwrap(), b"synthetic");
                cancel.store(true, Ordering::Relaxed);
            }
            assert_eq!(run.join().unwrap(), Err(expected));
            assert!(!path.exists());
        });
    }
    cancel.store(false, Ordering::Relaxed);
    assert_eq!(
        Crop::new(2, 1, &[12, 255])
            .unwrap()
            .recognize(exe, LIMIT, &cancel),
        Err(Failure::Failed)
    );
    let obstruction = fs::read_dir(root)
        .unwrap()
        .map(|entry| entry.unwrap())
        .find(|entry| entry.file_type().unwrap().is_file())
        .expect("worker did not create the synthetic obstruction");
    assert_eq!(
        fs::read(obstruction.path()).unwrap(),
        b"synthetic obstruction"
    );
    fs::remove_file(obstruction.path()).unwrap();
    assert_eq!(fs::read(unrelated.join("canary")).unwrap(), b"keep");
    assert_eq!(fs::read_dir(root).unwrap().count(), 2);
}

fn execute_synthetic_page(exe: &Path) {
    use inkroute::execution::Outcome::Attempted;
    let request = br#"{"version":1,"page":1,"available":["apple_vision","revcity"],"regions":[
        {"id":"pair","kind":"unknown_line","bbox":[2500,0,5000,5000]},
        {"id":"last","kind":"print","bbox":[2500,5000,5000,5000]}
    ]}"#;
    let page = Crop::new(4, 2, &[0, 17, 73, 9, 8, 31, 73, 7]).unwrap();
    let cancel = AtomicBool::new(false);
    let report = page
        .preflight_page(request)
        .unwrap()
        .execute(
            || !cancel.load(Ordering::Relaxed),
            |_| (),
            |_, _, frame| {
                let crop = Crop::new(frame.width, frame.height, &frame.pixels).unwrap();
                Ok(crop.recognize(exe, LIMIT, &cancel))
            },
        )
        .unwrap();
    let candidate = || Attempted(Ok(Some("  É\n".to_string())));
    assert_eq!(
        report.outcomes(),
        [
            vec![candidate(), candidate()],
            vec![Attempted(Err(Failure::Truncated))]
        ]
    );
}

fn main() {
    match env::args().nth(1).as_deref() {
        Some("--inkroute-worker-v1") => return worker(),
        Some("--helper") => return thread::sleep(LIMIT),
        _ => (),
    }
    env::set_var("INKROUTE_TEST_SECRET", "synthetic");
    env::set_var("INKROUTE_SCRATCH", "not-inherited");
    env::set_var("INKROUTE_HOST_PID", "not-inherited");
    assert_eq!(
        pixel_bounds([101, 97], [100, 200, 9800, 9600]),
        Some([2, 2, 97, 93])
    );
    assert_eq!(
        pixel_bounds([u32::MAX, 1], [0, 0, 10000, 10000]),
        Some([0, 0, u32::MAX, 1])
    );
    for bbox in [[0, 0, 1, 1], [0, 0, 10001, 1], [65535, 0, 2, 1]] {
        assert_eq!(pixel_bounds([100, 100], bbox), None);
    }
    assert!(Crop::new(0, 1, &[]).is_err());
    assert!(Crop::new(u32::MAX, u32::MAX, &[0]).is_err());
    assert!(Crop::new(2048, 2049, &vec![0; 2048 * 2049]).is_err());

    let exe = env::current_exe().unwrap();
    execute_synthetic_page(&exe);
    let cancel = AtomicBool::new(false);
    let run = |code, timeout| {
        Crop::new(2, 1, &[code, 255])
            .unwrap()
            .recognize(&exe, timeout, &cancel)
    };
    assert_eq!(run(0, LIMIT), Ok(Some("  É\n".into())));
    assert_eq!(run(1, LIMIT), Ok(None));
    for code in [2, 6, 7, 8] {
        assert_eq!(run(code, LIMIT), Err(Failure::Malformed));
    }
    assert_eq!(run(3, LIMIT), Err(Failure::Unavailable));
    assert_eq!(run(4, LIMIT), Err(Failure::Truncated));
    assert_eq!(run(5, LIMIT), Err(Failure::Failed));
    assert_eq!(run(14, LIMIT), Err(Failure::Failed));
    let short = Duration::from_millis(250);
    assert_eq!(run(9, short), Err(Failure::Timeout));
    let pixels = vec![0; 2048 * 2048];
    let flood = Crop::new(2048, 2048, &pixels).unwrap();
    assert_eq!(
        flood.recognize(&exe, LIMIT, &cancel),
        Err(Failure::Truncated)
    );
    let blocked = Crop::new(2048, 1024, &pixels[..2048 * 1024]).unwrap();
    assert_eq!(
        blocked.recognize(Path::new("worker"), LIMIT, &cancel),
        Err(Failure::Unavailable)
    );
    assert_eq!(
        blocked.recognize(&exe, short, &cancel),
        Err(Failure::Timeout)
    );
    thread::scope(|scope| {
        scope.spawn(|| {
            thread::sleep(short);
            cancel.store(true, Ordering::Relaxed);
        });
        assert_eq!(
            blocked.recognize(&exe, LIMIT, &cancel),
            Err(Failure::Cancelled)
        );
    });
    #[cfg(target_os = "macos")]
    scratch_lifecycle(&exe);
}
