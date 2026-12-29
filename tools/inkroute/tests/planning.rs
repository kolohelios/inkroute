use serde_json::Value;
use std::io::Write;
use std::process::{Command, Output, Stdio};

fn request() -> Value {
    serde_json::from_str(include_str!("../examples/sections.json")).unwrap()
}

fn invoke(bytes: &[u8]) -> Output {
    let mut child = Command::new(env!("CARGO_BIN_EXE_inkroute"))
        .arg("plan")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child.stdin.take().unwrap().write_all(bytes).unwrap();
    child.wait_with_output().unwrap()
}

fn plan(input: &Value) -> Value {
    let result = invoke(&serde_json::to_vec(input).unwrap());
    assert!(result.status.success());
    assert!(result.stderr.is_empty());
    serde_json::from_slice(&result.stdout).unwrap()
}

#[test]
fn preserves_scope_and_order_without_auto_approval() {
    let mut input = request();
    let out = plan(&input);
    assert_eq!(out["page"], input["page"]);
    assert_eq!(out["review_required"], true);
    assert_eq!(out["policy"], "local-lines-v1");
    let steps = out["steps"].as_array().unwrap();
    assert_eq!(steps.len(), 6);
    for (i, action) in [
        "recognize",
        "recognize",
        "compare",
        "segment",
        "segment",
        "skip",
    ]
    .iter()
    .enumerate()
    {
        assert_eq!(steps[i]["region"], input["regions"][i]);
        assert_eq!(steps[i]["action"], *action);
        assert!(steps[i]["missing"].as_array().unwrap().is_empty());
    }
    assert_eq!(steps[0]["engines"][0], "apple_vision");
    assert_eq!(steps[1]["engines"][0], "revcity");
    assert_eq!(steps[2]["engines"], input["available"]);
    input["available"].as_array_mut().unwrap().reverse();
    assert_eq!(plan(&input), out);
}

#[test]
fn never_substitutes_a_missing_engine() {
    let mut input = request();
    input["available"].as_array_mut().unwrap().truncate(1);
    let out = plan(&input);
    for i in [1, 2] {
        assert_eq!(out["steps"][i]["action"], "manual");
        assert_eq!(out["steps"][i]["missing"][0], "revcity");
        assert!(out["steps"][i]["engines"].as_array().unwrap().is_empty());
    }
}

#[test]
fn rejects_bad_input_atomically_without_echoing_content() {
    let mut input = request();
    for (field, value) in [("page", 0), ("version", 2)] {
        let mut bad = input.clone();
        bad[field] = value.into();
        reject(&serde_json::to_vec(&bad).unwrap());
    }
    for coords in [[0, 0, 0, 1], [0, 9999, 1, 2], [65535, 0, 2, 2]] {
        let mut bad = input.clone();
        bad["regions"][5]["bbox"] = serde_json::to_value(coords).unwrap();
        reject(&serde_json::to_vec(&bad).unwrap());
    }
    input["regions"][1]["id"] = input["regions"][0]["id"].clone();
    reject(&serde_json::to_vec(&input).unwrap());
    let mut extra = request();
    extra["path"] = "private-sentinel".into();
    reject(&serde_json::to_vec(&extra).unwrap());
    reject(b"private-sentinel");
    reject(&vec![b' '; 256 * 1024 + 1]);
}

fn reject(bytes: &[u8]) {
    let result = invoke(bytes);
    assert_eq!(result.status.code(), Some(2));
    assert!(result.stdout.is_empty());
    assert!(!String::from_utf8_lossy(&result.stderr).contains("private-sentinel"));
}
