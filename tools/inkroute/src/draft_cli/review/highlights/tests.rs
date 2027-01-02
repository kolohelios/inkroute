use super::*;

fn pieces<'a>(text: &'a str, ranges: &[Range<usize>]) -> Vec<&'a str> {
    ranges.iter().map(|r| &text[r.clone()]).collect()
}

#[test]
fn preserves_separate_changes_and_word_interiors() {
    let a = "École 1863, near the old bridge.";
    let b = "École 1868, near the old bridges!";
    let result = compare(a, b);
    assert_eq!(pieces(a, &result.local), ["3", "."]);
    assert_eq!(pieces(b, &result.cloud), ["8", "s!"]);
    let result = compare("Town hall", "Town new hall!");
    assert!(result.local.is_empty());
    assert_eq!(pieces("Town new hall!", &result.cloud), ["new ", "!"]);
}

#[test]
fn falls_back_for_either_long_line_without_truncation() {
    let short = "a ".repeat(MAX_WORDS);
    let long = format!("{short}a");
    assert!(!compare(&short, &short).coarse);
    let result = compare(&short, &long);
    assert!(result.coarse && result.local.is_empty());
    assert_eq!(pieces(&long, &result.cloud), ["a"]);
    assert!(compare(&long, &short).coarse);
}

#[test]
fn both_sides_leave_identical_unmarked_text() {
    fn remaining(text: &str, spans: &[Range<usize>]) -> String {
        let mut end = 0;
        let mut result = String::new();
        for span in spans {
            assert!(end <= span.start && span.start < span.end);
            result.push_str(&text[end..span.start]);
            end = span.end;
        }
        result.push_str(&text[end..]);
        result
    }
    let lines = [
        "",
        " ",
        "one two one",
        "one one two",
        "one two",
        "one  two",
        "one\ttwo",
        "<script>",
        "a 1 & 2 b",
        "A 3 & 4 B",
        "界。語",
        "界\u{202e}語",
        "e\u{301}",
        "é",
    ];
    for a in lines {
        for b in lines {
            let result = compare(a, b);
            assert_eq!(remaining(a, &result.local), remaining(b, &result.cloud));
            assert_eq!(result.local.is_empty() && result.cloud.is_empty(), a == b);
        }
    }
}

#[test]
fn numeric_hints_compare_runs_not_interpreted_values() {
    for (a, b) in [
        ("1863", "18G3"),
        ("03", "3"),
        ("4 4", "4"),
        ("12 3", "1 23"),
        ("1 2", "2 1"),
        ("", "½"),
        ("١٢", "١٣"),
        ("$18-", "£18-"),
        ("10€", "10£"),
        ("1,525", "1.525"),
        ("12/3", "12-3"),
        ("9:30", "9 30"),
    ] {
        assert!(numbers_differ(a, b));
        assert!(numbers_differ(b, a));
    }
    assert!(!numbers_differ("April 4, 1863", "May 4 1863"));
    assert!(!numbers_differ("two", "three"));
    assert!(!numbers_differ("paid 18.", "filed 18,"));
    assert!(!numbers_differ("$", "£"));
}
