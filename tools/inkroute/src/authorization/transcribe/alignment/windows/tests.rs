use super::super::align;
use super::*;

const A: &str = "Autumn leaves covered the road";
const B: &str = "Several parcels reached London";

fn item(id: u32, role: &str, y: u32, text: &str) -> Value {
    let height = if role == "band" { 100 } else { 20 };
    json!({"id":id,"role":role,"status":"candidate","bounds":[5,y,400,height],
        "sensitivity":[],"attempts":[{"engine":"apple_vision","status":"candidate","text":text}]})
}

fn rows(items: &[Value], cloud: &str) -> Value {
    align(&json!(items), cloud)["bands"][0]["lines"].clone()
}

#[test]
fn only_disagreements_point_to_local_evidence() {
    let items = [
        item(1, "band", 10, &format!("{A}\n\n{B}")),
        item(2, "text", 10, "autumn leaves covered the road."),
        item(3, "writing", 90, B),
    ];
    let lines = rows(&items, &format!("{A}\n{B}!"));
    assert!(lines[0].get("source_item_id").is_none());
    assert_eq!(lines[1]["local_line"], 3);
    assert_eq!(lines[1]["source_item_id"], 3);
    let changed = rows(&items, "Autumn leaves cover the road");
    assert_eq!(changed[0]["source_item_id"], 2);
    assert_eq!(changed[1]["status"], "unplaced");
    assert!(changed[1].get("source_item_id").is_none());
}

#[test]
fn cloud_cannot_supply_the_match_or_break_a_local_tie() {
    let band = item(1, "band", 10, A);
    let cloud = "Autumn leaves covered the long winding road";
    let window = item(2, "writing", 20, cloud);
    let alternative = "The end of constitutionalism";
    let weak = rows(
        &[
            item(1, "band", 10, "The end of industrialization"),
            item(2, "writing", 20, alternative),
        ],
        alternative,
    );
    assert_eq!(weak[0]["status"], "different");
    assert!(weak[0]["source_item_id"].is_null());
    for second in [cloud, "Autumn leaves covered the long winding roads"] {
        let result = rows(
            &[band.clone(), window.clone(), item(3, "text", 60, second)],
            cloud,
        );
        assert_eq!(result[0]["status"], "different");
        assert!(result[0]["source_item_id"].is_null());
    }
    let repeated = rows(
        &[
            item(1, "band", 10, &format!("{A}\nAutumnleavescoveredtheroad")),
            item(2, "writing", 20, A),
        ],
        &format!("{A}?"),
    );
    assert_eq!(repeated[0]["status"], "different");
    assert_eq!(repeated[1]["status"], "unplaced");
    assert!(!repeated.to_string().contains("source_item_id"));
}

#[test]
fn rejects_outside_oversize_sensitive_multiline_and_unread_windows() {
    let band = item(1, "band", 10, A);
    for (key, value) in [
        ("bounds", json!([5, 9, 400, 20])),
        ("bounds", json!([6, 10, 400, 20])),
        ("bounds", json!([5, 91, 400, 20])),
        ("bounds", json!([5, 10, 400, 51])),
        ("bounds", json!([5, 10, 59, 20])),
        ("sensitivity", json!(["protected"])),
        ("role", json!("label")),
        ("status", json!("unread")),
        (
            "attempts",
            json!([{"engine":"apple_vision","status":"candidate","text":format!("{A}\n{B}")}]),
        ),
    ] {
        let mut window = item(2, "writing", 20, A);
        window[key] = value;
        let result = rows(&[band.clone(), window], &format!("{A}!"));
        assert!(result[0]["source_item_id"].is_null(), "{key}");
    }
}

#[test]
fn rejects_inverted_and_equal_centers_and_short_repetitions() {
    for y in [20, 60] {
        let result = rows(
            &[
                item(1, "band", 10, &format!("{A}\n{B}")),
                item(2, "writing", 60, A),
                item(3, "text", y, B),
            ],
            &format!("{A}!\n{B}!"),
        );
        assert!(!result.to_string().contains("source_item_id"));
    }
    let repeated = "abc abc abc abc abc abc";
    let result = rows(
        &[item(1, "band", 10, repeated), item(2, "text", 20, repeated)],
        &format!("{repeated}!"),
    );
    assert!(result[0]["source_item_id"].is_null());
}

#[test]
fn oversized_evidence_discards_only_window_links() {
    let items = json!([
        item(1, "band", 10, A),
        item(2, "text", 20, A),
        item(3, "text", 60, &"a".repeat(65536))
    ]);
    let result = align(&items, &format!("{A}!"));
    assert_eq!(result["source_status"], "limit");
    assert_eq!(result["bands"][0]["lines"][0]["cloud_line"], 1);
    assert!(!result.to_string().contains("source_item_id"));
}
