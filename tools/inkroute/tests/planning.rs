use serde_json::Value;
use std::io::Write;
use std::process::{Command, Output, Stdio};

fn request() -> Value {
    serde_json::from_str(include_str!("../examples/sections.json")).unwrap()
}

fn invoke(bytes: &[u8]) -> Output {
    let binary = std::env::var_os("INKROUTE_TEST_BIN")
        .unwrap_or_else(|| env!("CARGO_BIN_EXE_inkroute").into());
    let mut child = Command::new(binary)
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
fn requires_string_engine_and_kind_labels() {
    let mut bad_engine = request();
    bad_engine["available"][0] = serde_json::json!({"apple_vision": null});
    let mut bad_kind = request();
    bad_kind["regions"][0]["kind"] = serde_json::json!({"print": null});
    for input in [bad_engine, bad_kind] {
        let output = invoke(&serde_json::to_vec(&input).unwrap());
        assert_eq!(output.status.code(), Some(2));
        assert!(output.stdout.is_empty());
        assert_eq!(output.stderr, b"inkroute: invalid_request\n");
    }
}

#[test]
fn accepts_exact_limits_and_rejects_an_extra_region() {
    let mut input = request();
    let mut region = input["regions"][2].clone();
    let regions = input["regions"].as_array_mut().unwrap();
    regions.clear();
    for index in 0..512 {
        region["id"] = format!("{index:064}").into();
        regions.push(region.clone());
    }
    let mut bytes = serde_json::to_vec(&input).unwrap();
    bytes.resize(256 * 1024, b' ');
    let output = invoke(&bytes);
    assert!(output.status.success());
    let plan: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(plan["steps"].as_array().unwrap().len(), 512);
    assert_eq!(plan["steps"][511]["region"], region);
    region["id"] = "extra".into();
    input["regions"].as_array_mut().unwrap().push(region);
    reject(&serde_json::to_vec(&input).unwrap());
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
