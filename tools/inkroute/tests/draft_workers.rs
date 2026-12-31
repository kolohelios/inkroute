#![cfg(feature = "local-recognition")]

use inkroute::{
    authorization::{DraftGrant, DraftOptions, RevCity},
    draft::Mode,
    execution::Abort,
    Crop,
};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    os::unix::fs::{symlink, DirBuilderExt, PermissionsExt},
    path::{Path, PathBuf},
    sync::atomic::{AtomicUsize, Ordering},
};

const TEXT: &str = "  É\t\"ink\"-\n ";
const BOXES: [[usize; 4]; 2] = [[10, 10, 44, 5], [10, 18, 44, 5]];
const PIN: &str = "abababababababababababababababababababababababababababababababab";

struct Scratch(PathBuf);

impl Scratch {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let scratch = loop {
            let i = NEXT.fetch_add(1, Ordering::Relaxed);
            let dir = env::temp_dir().join(format!("inkroute-draft-{}-{i}", std::process::id()));
            match fs::DirBuilder::new().mode(0o700).create(&dir) {
                Ok(()) => break Self(dir.canonicalize().unwrap()),
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(e) => panic!("create {}: {e}", dir.display()),
            }
        };
        // Workers have no PATH. Resolve tools on the host, including in Nix.
        for name in ["cat", "sleep"] {
            let tool = env::split_paths(&env::var_os("PATH").unwrap_or_default())
                .filter(|dir| dir.is_absolute())
                .map(|dir| dir.join(name))
                .find(|path| {
                    path.metadata()
                        .is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
                })
                .expect("host tool");
            symlink(tool, scratch.0.join(name)).unwrap();
        }
        fs::create_dir(scratch.0.join("runtime")).unwrap();
        scratch
    }

    fn script(&self, name: &str, body: &str) -> PathBuf {
        let path = self.0.join(name);
        let script = format!("#!/bin/sh\nset -eu\nroot=${{0%/*}}\n{body}\n");
        fs::write(&path, script).unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o700)).unwrap();
        path
    }

    fn worker(&self, name: &str, tag: char, reply: &str) -> PathBuf {
        self.worker_with_protocol(name, tag, "--inkroute-worker-v1", reply)
    }

    fn worker_with_protocol(&self, name: &str, tag: char, protocol: &str, reply: &str) -> PathBuf {
        let parent = if tag == 'W' { "root=${root%/*}\n" } else { "" };
        self.script(
            name,
            &format!(
                "{parent}[ \"$#\" = 1 ] && [ \"$1\" = {protocol} ] || {{ printf X >> \"$root/events\"; exit 99; }}\n\
             \"$root/cat\" > /dev/null\nprintf {tag} >> \"$root/events\"\n{reply}"
            ),
        )
    }

    fn trace(&self) -> String {
        fs::read_to_string(self.0.join("events")).unwrap()
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_file(self.0.join("runtime/inkroute-revcity"));
        let _ = fs::remove_dir(self.0.join("runtime"));
        if let Ok(entries) = fs::read_dir(&self.0) {
            for entry in entries.flatten() {
                let _ = fs::remove_file(entry.path());
            }
        }
        let _ = fs::remove_dir(&self.0);
    }
}

fn options(mode: Mode, vision: PathBuf, revcity: Option<RevCity>) -> DraftOptions {
    let recognizer = env::var_os("INKROUTE_RECOGNIZE_TEST_BIN")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_BIN_EXE_inkroute-recognize")))
        .canonicalize()
        .expect("real inkroute-recognize executable");
    DraftOptions {
        page: 7,
        mode,
        paragraphs: true,
        field_pairs: true,
        side_fields: true,
        allow_missing_value: false,
        deskew: false,
        recognizer,
        vision: Some(vision),
        revcity,
    }
}

fn pixels(width: usize, boxes: &[[usize; 4]]) -> Vec<u8> {
    let mut page = vec![255; width * 80];
    for &[x, y, w, h] in boxes {
        for row in y..y + h {
            page[row * width + x..row * width + x + w].fill(36);
        }
    }
    page
}

fn digest(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn report(bytes: Vec<u8>, page: &[u8], baseline: &str, boxes: &[[usize; 4]]) -> Value {
    let body = std::str::from_utf8(bytes.strip_suffix(b"\n").unwrap()).unwrap();
    let value: Value = serde_json::from_str(body).unwrap();
    assert_eq!(body.len(), value.to_string().len(), "compact JSON");
    assert_eq!(value["draft_version"], 1);
    assert_eq!(value["review_required"], true);
    assert_eq!(value["page"], 7);
    assert_eq!(value["baseline"], baseline);
    assert_eq!(value["layout_status"], "Scanned");
    assert_eq!(value["detected"], json!(boxes));
    assert_eq!(value["page_sha256"], digest(page));
    assert_eq!(value["lines"].as_array().unwrap().len(), boxes.len());
    for (line, &bounds) in value["lines"].as_array().unwrap().iter().zip(boxes) {
        let [_, _, w, h] = bounds;
        let stride = w + 24;
        let mut padded = vec![255; stride * (h + 24)];
        for row in padded.chunks_exact_mut(stride).skip(12).take(h) {
            row[12..12 + w].fill(36);
        }
        assert_eq!(line["pixel_bounds"], json!(bounds));
        assert_eq!(line["padding"], 12);
        assert_eq!(line["crop_sha256"], digest(&padded));
    }
    value
}

fn attempt(
    engine: &str,
    worker: &Path,
    status: &str,
    text: Option<&str>,
    pin: Option<&str>,
) -> Value {
    json!({"engine": engine, "status": status, "text": text,
           "worker_sha256": digest(&fs::read(worker).unwrap()), "runtime_sha256": pin})
}

fn assert_paragraphs(value: &Value, width: usize, text: Option<&str>) {
    assert_eq!(value["side_fields_version"], 1);
    assert_eq!(value["side_fields"], json!([]));
    assert_eq!(value["field_pairs_version"], 1);
    assert_eq!(value["field_pairs"], json!([]));
    assert_eq!(value["paragraphs_version"], 1);
    assert_eq!(
        value["paragraphs"],
        json!([{
            "id": "paragraph-1", "line_ids": ["line-1", "line-2"], "pixel_bounds": [10, 10, width, 13],
            "column": 1, "cell": null, "start_reason": "page_start", "text": text.map(|s| format!("{s} {s}")),
        }])
    );
}

const REPLY: &str = r#"printf '%s\n' '{"version":1,"text":"  É\t\"ink\"-\n "}'"#;

#[test]
fn source_revocation_reaches_the_active_child_and_stops_the_next_line() {
    use std::{
        thread,
        time::{Duration, Instant},
    };
    let scratch = Scratch::new();
    let vision = scratch.worker("synthetic vision", 'A', r#"exec "$root/sleep" 12"#);
    let page = pixels(100, &BOXES);
    let crop = Crop::new(100, 80, &page).unwrap();
    let grant = DraftGrant::new(&crop, options(Mode::Print, vision, None)).unwrap();
    let handle = grant.revoker();
    thread::scope(|scope| {
        let task = scope.spawn(move || grant.execute_local());
        let start = Instant::now();
        while fs::read(scratch.0.join("events"))
            .unwrap_or_default()
            .is_empty()
        {
            assert!(
                start.elapsed() < Duration::from_secs(6),
                "worker never started"
            );
            thread::sleep(Duration::from_millis(10));
        }
        let revoked = Instant::now();
        handle.revoke();
        assert_eq!(task.join().unwrap(), Err(Abort::Stale));
        assert!(revoked.elapsed() < Duration::from_secs(5));
    });
    assert_eq!(scratch.trace(), "A");
}

#[test]
fn print_preserves_text_and_groups_only_resolved_lines() {
    let page = pixels(100, &BOXES);
    let crop = Crop::new(100, 80, &page).unwrap();
    for (reply, status, text) in [
        (REPLY, "text", Some(TEXT)),
        ("echo broken", "malformed", None),
    ] {
        let scratch = Scratch::new();
        let vision = scratch.worker("synthetic vision", 'A', reply);
        let grant = || DraftGrant::new(&crop, options(Mode::Print, vision.clone(), None)).unwrap();
        if text.is_some() {
            let cancelled = grant();
            let revoker = cancelled.revoker();
            assert!(!revoker.revoked());
            revoker.clone().revoke();
            assert!(revoker.revoked());
            assert_eq!(cancelled.execute_local().unwrap_err(), Abort::Stale);
            assert!(!scratch.0.join("events").exists());
        }
        let value = report(
            grant().execute_local().unwrap(),
            &page,
            "print-grid-v6",
            &BOXES,
        );
        assert!(value.get("revcity_evidence_version").is_none());
        for line in value["lines"].as_array().unwrap() {
            assert_eq!(line["status"], status);
            assert_eq!(line["text"], json!(text));
            assert_eq!(
                line["attempts"],
                json!([attempt("apple_vision", &vision, status, text, None)])
            );
        }
        assert_paragraphs(&value, BOXES[0][2], text);
        assert_eq!(scratch.trace(), "AA");
    }
}

const EVIDENCE_PROTOCOL: &str = "--inkroute-revcity-evidence-v1";
const BINARY_REPLY: &str = r#"exec "$root/cat" "$root/ctc-reply""#;
const GREEDY: &str = "xx";

fn ctc_reply(text: &str, blank_scores: &[f32]) -> Vec<u8> {
    let mut bytes = b"CTC1".to_vec();
    bytes.extend(u16::try_from(text.len()).unwrap().to_be_bytes());
    bytes.extend(text.as_bytes());
    bytes.extend(u16::try_from(blank_scores.len()).unwrap().to_be_bytes());
    bytes.push(if blank_scores.is_empty() { 0 } else { 2 });
    for &blank in blank_scores {
        for (symbol, score) in [(0_u32, blank), (u32::from('x'), 1.0 - blank)] {
            bytes.extend(symbol.to_be_bytes());
            bytes.extend(score.to_be_bytes());
        }
    }
    bytes
}

#[test]
fn compare_never_selects_with_or_without_revcity_evidence() {
    // Run all RevCity cases sequentially: the process-local admission slot is nonblocking.
    for (evidence, reply, status, text, reject_post) in [
        (false, REPLY, "text", Some(TEXT), false),
        (false, "exit 1", "failed", None, false),
        (false, "exit 1", "failed", None, true),
        (true, BINARY_REPLY, "text", Some(GREEDY), false),
        (true, BINARY_REPLY, "text", Some(TEXT), false),
        (true, BINARY_REPLY, "malformed", None, false),
        (true, "exit 1", "failed", None, false),
        (true, "exit 99", "unavailable", None, false),
        (true, BINARY_REPLY, "text", Some(GREEDY), true),
    ] {
        let aspect_limited = status == "unavailable";
        let (width, boxes) = if aspect_limited {
            // The padded 524 × 29 crops exceed RevCity's 16:1 limit.
            (625, BOXES.map(|[x, y, _, h]| [x, y, 500, h]))
        } else {
            (100, BOXES)
        };
        let page = pixels(width, &boxes);
        let crop = Crop::new(u32::try_from(width).unwrap(), 80, &page).unwrap();
        let scratch = Scratch::new();
        let vision = scratch.worker("synthetic vision", 'A', REPLY);
        let worker = if evidence {
            if reply == BINARY_REPLY {
                // The greedy path x/blank/x yields xx, but x has greater total mass.
                let bytes = match text {
                    Some(GREEDY) => ctc_reply(GREEDY, &[0.375, 0.625, 0.375]),
                    Some(text) => ctc_reply(text, &[]),
                    None => b"CTC1\0\x01".to_vec(), // Missing the declared text and frame header.
                };
                fs::write(scratch.0.join("ctc-reply"), bytes).unwrap();
            }
            scratch.worker_with_protocol("runtime/inkroute-revcity", 'W', EVIDENCE_PROTOCOL, reply)
        } else {
            scratch.worker("runtime/inkroute-revcity", 'W', reply)
        };
        let verifier = scratch.0.join("runtime_pin.py");
        fs::write(&verifier, if reject_post { "reject\n" } else { "ok\n" }).unwrap();
        let verifier_script = format!(
            r#"
[ "$#" = 5 ] && [ "$1" = -IB ] && [ "$2" = "$root/runtime_pin.py" ] || exit 7
[ "$3" = verify ] && [ "$4" = "$root/runtime" ] && [ "$5" = {PIN} ] || exit 8
printf 'V\n' >> "$root/events"
read -r mode < "$2"
if [ "$mode" = reject ]; then
    [ "$("$root/cat" "$root/events")" = AV ] || exit 3
fi
"#
        );
        let python = scratch.script("fake python", &verifier_script);
        let grant = || {
            let rev = RevCity {
                worker: worker.clone(),
                pin: PIN.to_uppercase(),
                python: python.clone(),
                verifier: verifier.clone(),
            };
            let grant =
                DraftGrant::new(&crop, options(Mode::Compare, vision.clone(), Some(rev))).unwrap();
            if evidence {
                grant.with_revcity_evidence().unwrap()
            } else {
                grant
            }
        };
        if evidence && text == Some(GREEDY) && !reject_post {
            let revoked = grant();
            revoked.revoker().revoke();
            assert_eq!(revoked.execute_local().unwrap_err(), Abort::Stale);
            assert!(!scratch.0.join("events").exists());
        }
        let grant = grant();
        if reject_post {
            assert_eq!(grant.execute_local().unwrap_err(), Abort::Stale);
            assert_eq!(scratch.trace(), "AV\nWV\n");
            continue;
        }
        let value = report(
            grant.execute_local().unwrap(),
            &page,
            "compare-lines-v2",
            &boxes,
        );
        assert_eq!(
            value.get("revcity_evidence_version"),
            evidence.then_some(&json!(1))
        );
        for line in value["lines"].as_array().unwrap() {
            assert_eq!(line["action"], "compare");
            assert_eq!(line["status"], "comparison");
            assert_eq!(line["text"], Value::Null);
            let mut attempts = line["attempts"].clone();
            let alternatives = attempts[1].as_object_mut().unwrap().remove("alternatives");
            if evidence {
                let alternatives =
                    alternatives.expect("enabled RevCity attempt has alternatives key");
                if text == Some(GREEDY) {
                    assert_eq!(alternatives["decoder"], "ctc-prefix-v1");
                    assert_eq!(alternatives["steps"], 3);
                    assert_eq!(alternatives["characters"][0]["symbol"], "x");
                    assert_eq!(alternatives["characters"][1]["start"], 2);
                    assert_eq!(alternatives["lines"][0]["text"], "x");
                    assert_eq!(alternatives["lines"][1]["text"], GREEDY);
                } else {
                    assert_eq!(alternatives, Value::Null);
                }
            } else {
                assert!(alternatives.is_none());
            }
            assert_eq!(
                attempts,
                json!([
                    attempt("apple_vision", &vision, "text", Some(TEXT), None),
                    attempt(
                        "revcity",
                        &worker,
                        status,
                        text,
                        (!aspect_limited).then_some(PIN)
                    ),
                ])
            );
        }
        assert_paragraphs(&value, boxes[0][2], None);
        let trace = if aspect_limited {
            "AA"
        } else {
            "AV\nWV\nAV\nWV\n"
        };
        assert_eq!(scratch.trace(), trace);
    }
}
