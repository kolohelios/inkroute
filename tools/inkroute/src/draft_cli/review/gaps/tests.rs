use super::super::render;
use serde_json::{json, Value};

fn page() -> Value {
    json!({"width":100,"height":100,"items":[
        {"id":1,"role":"band","status":"candidate","bounds":[0,0,100,20],
            "attempts":[{"text":"Opening\n\n<local>"}]},
        {"id":2,"role":"band","status":"unread","bounds":[0,20,100,30]},
        {"id":3,"role":"writing","status":"failed"},
        {"id":4,"role":"band","status":"candidate","bounds":[0,50,100,50],
            "attempts":[{"text":"loose\nclosing"}]}
    ],"cloud":{"mode":"simulation","status":"candidate","text":"Opening\n\n<script>1863\nend\u{202e}",
        "alignment":{"policy":"band-lines-v2","status":"ready","unplaced_cloud_lines":[3],"bands":[
            {"item_id":1,"lines":[{"local_line":1,"cloud_line":1,"status":"same"},
                {"local_line":3,"cloud_line":null,"status":"unplaced"}]},
            {"item_id":4,"lines":[{"local_line":1,"cloud_line":null,"status":"unplaced"},
                {"local_line":2,"cloud_line":4,"status":"different","basis":"spelling"}]}
        ]}}})
}

#[test]
fn gaps_preserve_band_order_omissions_and_escaped_context() {
    let html = render(&[], &page(), "draft");
    let gap = html
        .split_once("id=\"cloud-gap-1\"")
        .unwrap()
        .1
        .split_once("</article>")
        .unwrap()
        .0;
    assert!(gap.contains("Passage 1 of 1 · Simulation (not sent)"));
    assert!(gap.contains("Previous pair:") && gap.contains("Next pair:"));
    assert!(gap.contains("weaker spelling suggestion") && gap.contains("end⟦U+202E⟧"));
    assert!(gap.contains("&lt;script&gt;1863") && !gap.contains("<script>"));
    let (left, right) = gap.split_once("data-omitted=\"2\"").unwrap();
    assert!(left.contains("&lt;local&gt;") && right.contains("loose"));
    assert!(right.contains("href=\"#box-2\""));
    assert_eq!(gap.matches("data-omitted=").count(), 1);
    assert!(!gap.contains("Next passage") && !gap.contains("Previous passage"));
    assert!(html.contains("Local bands omitted from the draft: 1 (not counted as lines)"));
    assert!(html.contains("Unpaired passages containing numbers:"));
    assert!(!html.contains("Check numbers in paired lines:"));
    for target in [
        "band-1-line-1",
        "band-1-line-3",
        "band-4-line-1",
        "band-4-line-2",
    ] {
        assert!(gap.contains(&format!("href=\"#{target}\"")));
        assert_eq!(html.matches(&format!("id=\"{target}\"")).count(), 1);
    }
}

#[test]
fn no_groups_for_limits_failed_receipts_or_inverted_pairs() {
    let report = page();
    for field in [
        "/cloud/status",
        "/cloud/alignment/status",
        "/cloud/alignment/bands/1/lines/1/cloud_line",
    ] {
        let mut value = report.clone();
        *value.pointer_mut(field).unwrap() = match field {
            "/cloud/status" => json!("failed"),
            "/cloud/alignment/status" => json!("limit"),
            _ => json!(1),
        };
        let html = render(&[], &value, "draft");
        assert!(!html.contains("cloud-gap-"));
        if field == "/cloud/status" {
            assert!(!html.contains("1863"));
        }
    }
}
