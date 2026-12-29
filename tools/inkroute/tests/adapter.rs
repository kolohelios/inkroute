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
    assert_eq!(env::current_dir().unwrap(), Path::new("/"));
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
        _ => unreachable!(),
    }
}

fn main() {
    match env::args().nth(1).as_deref() {
        Some("--inkroute-worker-v1") => return worker(),
        Some("--helper") => return thread::sleep(LIMIT),
        _ => (),
    }
    env::set_var("INKROUTE_TEST_SECRET", "synthetic");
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
}
