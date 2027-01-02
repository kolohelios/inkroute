use super::*;

#[test]
fn receipt_is_bound_to_one_route_request_and_spend_limit() {
    let live = json!({"version":1,"model":MODEL,"provider":PROVIDER,
        "request_sha256":"example", "mode":"live", "cost_nanousd":MAX_NANOUSD,
        "text":"One line\nTwo lines"});
    let read = |r: &Value| receipt(r.to_string().as_bytes(), "example");
    assert!(read(&live).is_some());
    for (key, value) in [
        ("version", json!(2)),
        ("model", json!("other")),
        ("provider", json!("alibaba")),
        ("mode", json!("simulation")),
        ("mode", json!("declined")),
        ("mode", json!("other")),
        ("request_sha256", json!("other")),
        ("cost_nanousd", json!(0)),
        ("cost_nanousd", json!(1.5)),
        ("cost_nanousd", json!(MAX_NANOUSD + 1)),
        ("text", json!("\0")),
        ("text", json!("a".repeat(65537))),
        ("extra", Value::Null),
    ] {
        let mut bad = live.clone();
        bad[key] = value;
        assert!(read(&bad).is_none(), "{key}");
    }
    let duplicate = live.to_string().replacen('{', "{\"version\":1,", 1);
    assert!(receipt(duplicate.as_bytes(), "example").is_none());
    assert!(receipt(format!("{live}{{}}").as_bytes(), "example").is_none());
}

#[test]
fn masks_secondary_readings_and_recovery_share_the_dispatch_gate() {
    let band = json!({"role":"band","status":"candidate","sensitivity":[],
        "attempts":[{"text":"Reading"}]});
    let mut report = json!({"items":[band]});
    assert_eq!(skip(&report).unwrap(), None);
    report["items"][0]["recovery"] = json!({"attempts":[{"text":"SSN"}]});
    assert_eq!(skip(&report).unwrap(), Some("protected_context"));
    report["items"][0]["recovery"]["attempts"] = json!(vec![json!({"text":null}); 95]);
    assert_eq!(skip(&report).unwrap(), Some("attempt_budget"));
    report["items"][0]["attempts"] = json!([{"text":"Reading"},{"text":"blood"}]);
    assert_eq!(skip(&report).unwrap(), Some("protected_context"));
    let masked = json!({"items":[band,{"role":"mask"}]});
    assert_eq!(skip(&masked).unwrap(), Some("protected_context"));
}
