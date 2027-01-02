//! Offline, read-only rendering. Report strings are only ever written as text.

mod gaps;
mod highlights;

use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::fmt::Write as _;

const CSS: &str = include_str!("review/page.css");

// In triage order. These static keys are safe CSS class names.
const STATUSES: &[(&str, &str)] = &[
    ("disagreement", "Disagreement"),
    ("failed", "Failed"),
    ("limit", "Limit reached"),
    ("unread", "Unread"),
    ("withheld", "Withheld"),
    ("unexamined", "Unexamined"),
    ("unknown", "Unknown status"),
    ("candidate", "Candidate only"),
    ("no_mark", "No mark detected"),
];

const RECOVERY_STATUSES: &[(&str, &str)] = &[
    ("disagreement", "Disagreement"),
    ("candidate", "Candidate readings"),
    ("failed", "Failed"),
    ("unread", "Still unread"),
    ("skipped", "Skipped"),
    ("", "Unknown status"),
];

fn recovery_index(value: &Value) -> usize {
    RECOVERY_STATUSES
        .iter()
        .position(|&(key, _)| key == plain(&value["status"]))
        .unwrap_or(RECOVERY_STATUSES.len() - 1)
}

fn status_index(key: &str) -> usize {
    STATUSES.iter().position(|&(k, _)| k == key).unwrap_or(6)
}

fn plain(value: &Value) -> &str {
    value.as_str().unwrap_or("")
}

fn list(value: &Value) -> &[Value] {
    value.as_array().map_or(&[], Vec::as_slice)
}

fn number(value: &Value) -> Option<u32> {
    u32::try_from(value.as_u64()?).ok()
}

fn text(out: &mut String, input: &str) {
    let mut start = 0;
    for (i, ch) in input.char_indices() {
        let replacement = match ch {
            '&' => "&amp;",
            '<' => "&lt;",
            '>' => "&gt;",
            '"' => "&quot;",
            '\'' => "&#39;",
            '\n' => "<br>",
            // Expose controls and invisible formatting, including bidi marks,
            // embeddings, overrides, isolates and deprecated directional controls.
            c if c.is_control()
                || matches!(c,
                    '\u{00AD}' | '\u{034F}' | '\u{0600}'..='\u{0605}' | '\u{061C}' | '\u{06DD}' |
                    '\u{070F}' | '\u{0890}'..='\u{0891}' | '\u{08E2}' | '\u{115F}'..='\u{1160}' |
                    '\u{17B4}'..='\u{17B5}' |
                    '\u{180B}'..='\u{180F}' | '\u{200B}'..='\u{200F}' | '\u{2028}'..='\u{202E}' |
                    '\u{2060}'..='\u{206F}' | '\u{3164}' | '\u{FEFF}' | '\u{FFA0}' |
                    '\u{FFF9}'..='\u{FFFB}' | '\u{110BD}' | '\u{110CD}' | '\u{13430}'..='\u{1343F}' |
                    '\u{1BCA0}'..='\u{1BCA3}' | '\u{1D173}'..='\u{1D17A}' | '\u{E0000}'..='\u{E007F}'
                ) =>
            {
                out.push_str(&input[start..i]);
                let _ = write!(out, "⟦U+{:04X}⟧", u32::from(c));
                start = i + ch.len_utf8();
                continue;
            }
            _ => continue,
        };
        out.push_str(&input[start..i]);
        out.push_str(replacement);
        start = i + ch.len_utf8();
    }
    out.push_str(&input[start..]);
}

fn base64(out: &mut String, bytes: &[u8]) {
    const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut chunks = bytes.chunks_exact(3);
    for chunk in chunks.by_ref() {
        let [a, b, c] = [chunk[0], chunk[1], chunk[2]];
        for i in [
            a >> 2,
            (a & 3) << 4 | b >> 4,
            (b & 15) << 2 | c >> 6,
            c & 63,
        ] {
            out.push(char::from(ALPHABET[usize::from(i)]));
        }
    }
    let tail = chunks.remainder();
    if let [a, rest @ ..] = tail {
        let b = rest.first().copied().unwrap_or(0);
        out.push(char::from(ALPHABET[usize::from(*a >> 2)]));
        out.push(char::from(ALPHABET[usize::from((*a & 3) << 4 | b >> 4)]));
        out.push(if rest.is_empty() {
            '='
        } else {
            char::from(ALPHABET[usize::from((b & 15) << 2)])
        });
        out.push('=');
    }
}

struct Item<'a> {
    id: u32,
    bounds: Option<[u32; 4]>,
    status: usize,
    value: &'a Value,
}

fn bounds(value: &Value, width: u32, height: u32) -> Option<[u32; 4]> {
    let [x, y, w, h] = list(value) else {
        return None;
    };
    let (x, y, w, h) = (number(x)?, number(y)?, number(w)?, number(h)?);
    if w == 0 || h == 0 || x.checked_add(w)? > width || y.checked_add(h)? > height {
        return None;
    }
    Some([x, y, w, h])
}

struct Path<'a> {
    upper: u32,
    lower: u32,
    continuation: &'a str,
    points: Vec<(u32, u32)>,
}

fn paths<'a>(value: &'a Value, ids: &HashSet<u32>, width: u32, height: u32) -> Vec<Path<'a>> {
    list(value)
        .iter()
        .filter_map(|value| {
            let (upper, lower) = (number(&value["upper"])?, number(&value["lower"])?);
            if !ids.contains(&upper) || !ids.contains(&lower) {
                return None;
            }
            let points: Vec<_> = list(&value["path"])
                .iter()
                .map(|point| {
                    let [x, y] = list(point) else { return None };
                    let (x, y) = (number(x)?, number(y)?);
                    (x <= width && y <= height).then_some((x, y))
                })
                .collect::<Option<_>>()?;
            Some(Path {
                upper,
                lower,
                continuation: plain(&value["continuation"]),
                points,
            })
        })
        .collect()
}

fn source(
    out: &mut String,
    png: &[u8],
    width: u32,
    height: u32,
    items: &[Item<'_>],
    paths: &[Path<'_>],
) {
    out.push_str("<section class=\"panel source\" id=\"source\"><h2>Source image</h2><label><input type=\"checkbox\" id=\"clean\"> Hide annotations</label> <label><input type=\"checkbox\" id=\"zoom\"> Native size</label><figure>\
                  <div class=\"image-scroll\" role=\"region\" aria-label=\"Scrollable marked source\" tabindex=\"0\">");
    let _ = write!(out, "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"{width}\" height=\"{height}\" \
        viewBox=\"0 0 {width} {height}\" aria-label=\"Source image with numbered review regions\">\
        <image id=\"source-pixels\" aria-hidden=\"true\" width=\"{width}\" height=\"{height}\" href=\"data:image/png;base64,");
    base64(out, png);
    out.push_str("\"/>");
    for item in items {
        if let Some([x, y, w, h]) = item.bounds {
            let (class, _) = STATUSES[item.status];
            let _ = write!(
                out,
                "<rect class=\"box {class}\" fill=\"none\" x=\"{x}\" y=\"{y}\" width=\"{w}\" height=\"{h}\"/>"
            );
        }
    }
    for (i, path) in paths.iter().enumerate() {
        if path.points.len() < 2 {
            continue;
        }
        let _ = write!(
            out,
            "<polyline class=\"route\" id=\"trace-{}\" points=\"",
            i + 1
        );
        for (j, (x, y)) in path.points.iter().enumerate() {
            if j != 0 {
                out.push(' ');
            }
            let _ = write!(out, "{x},{y}");
        }
        out.push_str("\"/>");
    }

    // Use a local grid to keep badges legible when nested boxes share a corner.
    // Placement work per item is bounded even on a very crowded page.
    let max_id = items.iter().map(|item| item.id).max().unwrap_or(1);
    let digits = f64::from(max_id.ilog10() + 1);
    let font = (f64::from(width) / 45.0).min(f64::from(height) / 1.55);
    let (bw, bh) = ((digits * 0.66 + 0.62) * font, 1.45 * font);
    let (dx, dy) = (bw + font * 0.12, bh + font * 0.12);
    let last_col = ((f64::from(width) - bw) / dx).max(0.0) as u32;
    let last_row = ((f64::from(height) - bh) / dy).max(0.0) as u32;
    let mut occupied = HashSet::new();
    for item in items {
        let Some([x, y, _, _]) = item.bounds else {
            continue;
        };
        let id = item.id;
        let (class, label) = STATUSES[item.status];
        let (col, row) = (
            ((f64::from(x) / dx).round() as u32).min(last_col),
            ((f64::from(y) / dy).round() as u32).min(last_row),
        );
        let (c, r) = [
            (0_i64, 0_i64),
            (1, 0),
            (0, 1),
            (-1, 0),
            (0, -1),
            (1, 1),
            (-1, 1),
            (1, -1),
            (-1, -1),
            (2, 0),
            (0, 2),
            (-2, 0),
            (0, -2),
        ]
        .into_iter()
        .find_map(|(dc, dr)| {
            let c = u32::try_from(i64::from(col) + dc).ok()?;
            let r = u32::try_from(i64::from(row) + dr).ok()?;
            (c <= last_col && r <= last_row && occupied.insert((c, r))).then_some((c, r))
        })
        .unwrap_or((col, row));
        let (bx, by) = (f64::from(c) * dx, f64::from(r) * dy);
        let (cx, cy, radius) = (bx + bw / 2.0, by + bh / 2.0, font * 0.25);
        let _ = write!(out, "<line class=\"leader {class}\" x1=\"{x}\" y1=\"{y}\" x2=\"{cx:.3}\" y2=\"{cy:.3}\"/>\
            <a class=\"marker {class}\" id=\"box-{id}\" href=\"#item-{id}\" aria-label=\"Item {id}: {label}\">\
            <title>Item {id}: {label}</title><rect class=\"pin\" x=\"{bx:.3}\" y=\"{by:.3}\" width=\"{bw:.3}\" \
            height=\"{bh:.3}\" rx=\"{radius:.3}\"/><text x=\"{cx:.3}\" y=\"{cy:.3}\" font-size=\"{font:.3}\" \
            text-anchor=\"middle\" dominant-baseline=\"central\">{id}</text></a>");
    }
    out.push_str("</svg></div><figcaption>Choose a numbered badge to open its review item. Dashed lines show reported paths.\
                  </figcaption></figure></section>");
}

fn status(out: &mut String, index: usize) {
    let (class, label) = STATUSES[index];
    let _ = write!(out, "<span class=\"status {class}\">{label}</span>");
}

fn metric(out: &mut String, label: &str, value: &Value) {
    if let Some(n) = value.as_f64() {
        let _ = write!(out, " <span class=\"muted\">· {label} {n:.4}</span>");
    }
}

fn token(out: &mut String, value: &Value) {
    out.push_str("<bdi class=\"token\">");
    if let Some(s) = value.as_str().filter(|s| !s.is_empty()) {
        text(out, s);
    } else {
        out.push_str("(empty)");
    }
    out.push_str("</bdi>");
}

fn candidates(out: &mut String, entries: &[Value], key: &str, metric_key: &str) {
    out.push_str("<ul class=\"options\">");
    for candidate in entries {
        out.push_str("<li>");
        token(out, &candidate[key]);
        metric(out, metric_key, &candidate[metric_key]);
        out.push_str("</li>");
    }
    out.push_str("</ul>");
}

fn alternatives(out: &mut String, value: &Value) {
    let lines = list(&value["lines"]);
    let words = list(&value["words"]);
    let characters = list(&value["characters"]);
    if lines.is_empty() && words.is_empty() && characters.is_empty() {
        return;
    }
    out.push_str("<details><summary>Model alternatives</summary><p class=\"muted\">Scores are uncalibrated, not \
                  confidence estimates. Word and character alternatives are not complete readings.");
    metric(out, "retained path mass", &value["retained_mass"]);
    metric(
        out,
        "mass with a different word count",
        &value["incompatible_word_count_mass"],
    );
    out.push_str("</p>");
    if !lines.is_empty() {
        out.push_str("<details><summary>Complete alternative readings</summary>");
        candidates(out, lines, "text", "mass");
        out.push_str("</details>");
    }
    if !words.is_empty() {
        let _ = write!(
            out,
            "<details><summary>Word alternatives ({})</summary><ol class=\"options\">",
            words.len()
        );
        for word in words {
            out.push_str("<li>Greedy word: ");
            token(out, &word["text"]);
            metric(out, "mass", &word["greedy_mass"]);
            if let Some(count) = word["omitted_candidate_count"].as_u64().filter(|&n| n > 0) {
                let _ = write!(out, " <span class=\"muted\">· {count} omitted</span>");
                metric(out, "omitted mass", &word["omitted_mass"]);
            }
            let entries = list(&word["candidates"]);
            if !entries.is_empty() {
                candidates(out, entries, "text", "mass");
            }
            out.push_str("</li>");
        }
        out.push_str("</ol></details>");
    }
    if !characters.is_empty() {
        let _ = write!(
            out,
            "<details><summary>Character alternatives ({})</summary><ol class=\"options\">",
            characters.len()
        );
        for character in characters {
            out.push_str("<li>Greedy symbol: ");
            token(out, &character["symbol"]);
            if let Some(peak) = character["peak_step"].as_u64() {
                let _ = write!(out, " <span class=\"muted\">· peak step {peak}</span>");
            }
            metric(out, "emission", &character["emission"]);
            metric(out, "blank emission", &character["blank"]);
            let entries = list(&character["competitors"]);
            if !entries.is_empty() {
                candidates(out, entries, "symbol", "emission");
            }
            out.push_str("</li>");
        }
        out.push_str("</ol></details>");
    }
    out.push_str("</details>");
}

fn excerpt(out: &mut String, input: &str) {
    marked_excerpt(out, input, &[]);
}

fn marked_excerpt(out: &mut String, input: &str, marks: &[std::ops::Range<usize>]) {
    out.push_str("<div class=\"excerpt\" dir=\"auto\">");
    if input.is_empty() {
        out.push_str("<span class=\"muted\">(empty)</span>");
    } else {
        let mut start = 0;
        for range in marks {
            text(out, &input[start..range.start]);
            let change = &input[range.clone()];
            if change.trim().is_empty() {
                out.push_str("<mark class=\"spacing\" title=\"Spacing difference\">");
            } else {
                out.push_str("<mark>");
            }
            text(out, change);
            out.push_str("</mark>");
            start = range.end;
        }
        text(out, &input[start..]);
    }
    out.push_str("</div>");
}

const WRITING_ROLE: &str = "Possible writing line";

fn role(value: &Value) -> &str {
    match plain(&value["role"]) {
        "band" => "Text band",
        "node" => "Shape",
        "body" => "Shape body",
        "label" => "Label",
        "value" => "Value",
        "row" => "Row",
        "writing" => WRITING_ROLE,
        "text" => "Text",
        "mask" => "Mask",
        _ => "Other region",
    }
}

fn recovery_summary(out: &mut String, items: &[Item<'_>]) {
    let mut groups = [const { Vec::new() }; RECOVERY_STATUSES.len()];
    for item in items {
        let recovery = &item.value["recovery"];
        if recovery.is_object() {
            groups[recovery_index(recovery)].push(item.id);
        }
    }
    if groups.iter().all(Vec::is_empty) {
        return;
    }
    out.push_str("<section class=\"recovery\" id=\"recovery-index\" tabindex=\"-1\">\
                  <h3>Automatic recovery triage</h3><p class=\"muted\">\
                  Jump to recovery results by item number. These do not change the original review status.\
                  </p><ul class=\"recovery-groups\" role=\"list\">");
    for ((_, label), ids) in RECOVERY_STATUSES.iter().zip(groups) {
        if ids.is_empty() {
            continue;
        }
        let _ = write!(
            out,
            "<li><strong>{label} ({})</strong> <span class=\"recovery-links\">",
            ids.len()
        );
        for id in ids {
            let _ = write!(
                out,
                "<a href=\"#recovery-{id}\" aria-label=\"{label}: item {id}\">{id}</a>"
            );
        }
        out.push_str("</span></li>");
    }
    out.push_str("</ul></section>");
}

const HANDWRITING_SECOND_OPINION: &str = "trocr_small_handwritten";
const HISTORICAL_HANDWRITING_COMPARISON: &str = "aps_trocr_18c_obb";

fn word_differences(out: &mut String, value: &Value, reader: &str) {
    let changes = list(value);
    if changes.is_empty() {
        return;
    }
    out.push_str("<p><strong>Different words · Vision / ");
    text(out, reader);
    out.push_str("</strong><br>Compared by position only. Check the full readings for missing or split words.</p><ul>");
    for change in changes {
        let (Some(pos), Some(start), Some(end)) = (
            number(&change["position"]),
            number(&change["common_prefix_bytes"]),
            number(&change["common_suffix_bytes"]),
        ) else {
            continue;
        };
        let _ = write!(out, "<li>{pos}: ");
        for key in ["vision", "other"] {
            if key == "other" {
                out.push_str(" / ");
            }
            let word = plain(&change[key]);
            let (a, b) = (start as usize, word.len().saturating_sub(end as usize));
            out.push_str("<bdi>");
            if let Some(mid) = word.get(a..b) {
                text(out, &word[..a]);
                out.push_str("<mark>");
                text(out, mid);
                out.push_str("</mark>");
                text(out, &word[b..]);
            } else {
                text(out, word);
            }
            out.push_str("</bdi>");
        }
        out.push_str("</li>");
    }
    out.push_str("</ul>");
}

fn straddled_lines(item: &Item<'_>, roles: &HashMap<u32, &str>) -> Option<[u32; 2]> {
    if plain(&item.value["role"]) != "label" {
        return None;
    }
    let [first, second] = list(&item.value["recovery"]["straddled_line_ids"]) else {
        return None;
    };
    let (first, second) = (number(first)?, number(second)?);
    (first != second
        && [first, second]
            .iter()
            .all(|id| roles.get(id) == Some(&WRITING_ROLE)))
    .then_some([first, second])
}

fn recovery_card(
    out: &mut String,
    item: &Item<'_>,
    roles: &HashMap<u32, &str>,
    width: u32,
    height: u32,
) {
    let recovery = &item.value["recovery"];
    if !recovery.is_object() {
        return;
    }
    let id = item.id;
    let (_, label) = RECOVERY_STATUSES[recovery_index(recovery)];
    let _ = write!(out, "<section class=\"recovery\" id=\"recovery-{id}\" tabindex=\"-1\">\
        <h4>Automatic recovery · Item {id}</h4><p><strong>{label}</strong> · Original status unchanged.\
        <br><a href=\"#recovery-index\">Back to recovery triage</a></p>");
    if let Some(other) =
        number(&recovery["deferred_for_item_id"]).filter(|n| *n != id && roles.contains_key(n))
    {
        let _ = write!(
            out,
            "<p>This region was deferred for a larger crop. \
            <a href=\"#item-{other}\">Compare item {other}</a>. \
            Its reading may include other words.</p>"
        );
    }
    if plain(&item.value["role"]) == "label"
        && recovery["after_line_comparisons"].as_bool() == Some(true)
    {
        out.push_str(
            "<p>The label’s visual retry was scheduled after handwriting comparisons to share a limited budget. \
            This note describes scheduling only.</p>",
        );
    }
    if let Some([first, second]) = straddled_lines(item, roles) {
        let _ = write!(
            out,
            "<p>The label’s visual retry was scheduled after handwriting comparisons because it overlaps \
            two lines with primary readings: <a href=\"#item-{first}\">item {first}</a> and \
            <a href=\"#item-{second}\">item {second}</a>. This does not mean either line was compared \
            or that the label contains the same words.</p>"
        );
    }
    let attempts = list(&recovery["attempts"]);
    if let Some(first) = attempts.first() {
        if let Some([x, y, w, h]) = bounds(&first["bounds"], width, height) {
            let caption = match plain(&first["engine"]) {
                HANDWRITING_SECOND_OPINION | HISTORICAL_HANDWRITING_COMPARISON => {
                    "Original crop before padding"
                }
                _ => "Original crop before enhancement",
            };
            let _=write!(out,"<figure><svg class=\"crop\" viewBox=\"{x} {y} {w} {h}\" role=\"img\" aria-label=\"Original pixels for item {id}\"><use href=\"#source-pixels\"/></svg><figcaption>{caption}</figcaption></figure>");
        }
    }
    out.push_str("<p class=\"notice\">Broader context may refer to different words. ");
    out.push_str("No reading is selected or approved.</p>");
    if !plain(&recovery["reason"]).is_empty() {
        out.push_str("<p>Reason: ");
        match plain(&recovery["reason"]) {
            "insufficient_ink_or_crop_limit" => {
                out.push_str("No suitable ink crop within the pixel limit.")
            }
            "protected_context" => {
                out.push_str("A mask or sensitivity hint prevented further processing.")
            }
            "attempt_budget" => out.push_str("No recovery slots remained."),
            "comparison_budget" => out.push_str("No handwriting comparison slots remained."),
            "batch_pixels" => {
                out.push_str("The remaining batch pixel budget was too small for another crop.")
            }
            "time_budget" => out.push_str("Too little time remained for another reading."),
            _ => token(out, &recovery["reason"]),
        }
        out.push_str("</p>");
    }
    let mut seen = HashSet::new();
    let mut nearby = list(&recovery["context_ids"])
        .iter()
        .filter_map(number)
        .filter(|&other| other > 0 && other != id && seen.insert(other))
        .peekable();
    if nearby.peek().is_some() {
        out.push_str("<p class=\"recovery-links\">Nearby regions:");
        for other in nearby {
            if let Some(name) = roles.get(&other) {
                let _ = write!(out, " <a href=\"#item-{other}\">{other} · {name}</a>");
            } else {
                let _ = write!(
                    out,
                    " <span class=\"muted\">Item {other} not in this report</span>"
                );
            }
        }
        out.push_str("</p>");
    }
    if attempts.is_empty() {
        out.push_str("<p class=\"muted\">No recovery attempts recorded.</p>");
    } else {
        out.push_str("<ul class=\"readings\" role=\"list\">");
        for attempt in attempts {
            let engine_key = plain(&attempt["engine"]);
            let engine = match engine_key {
                "apple_vision" => "Apple Vision",
                HANDWRITING_SECOND_OPINION => "TrOCR small handwritten",
                HISTORICAL_HANDWRITING_COMPARISON => "APS historical TrOCR",
                _ => "Unknown engine",
            };
            let outcome = match plain(&attempt["status"]) {
                "candidate" => "Candidate only",
                "unread" => "Unread",
                "failed" => "Failed",
                _ => "Unknown status",
            };
            let _ = write!(out, "<li><p><strong>{engine}</strong> · {outcome}</p>");
            if engine_key == HANDWRITING_SECOND_OPINION {
                out.push_str("<p>Automatic handwriting second opinion. ");
                out.push_str(match plain(&attempt["trigger"]) {
                    "reader_disagreement" => "The original line readers disagreed.",
                    "band_mismatch" => {
                        "The line’s words did not match the overlapping broader reading."
                    }
                    _ => "No recognized trigger was reported.",
                });
                out.push_str("</p><p class=\"notice\"><strong>Unverified:</strong> TrOCR may invent fluent text \
                              even from blank areas. Check the source and compare with any original OCR attempts below.</p>");
            } else if engine_key == HISTORICAL_HANDWRITING_COMPARISON {
                out.push_str("<p>Optional historical handwriting comparison. ");
                out.push_str(match plain(&attempt["trigger"]) {
                    "historical_line" => {
                        "A nonempty writing or script line was localized; reader disagreement is not required."
                    }
                    _ => "No recognized trigger was reported.",
                });
                out.push_str("</p><p class=\"notice\"><strong>Unverified:</strong> This model may invent or repeat text. \
                              Check the original image and compare with any original OCR attempts below.</p>");
            }
            out.push_str("<p class=\"muted\">Preparation: ");
            token(out, &attempt["preparation"]);
            out.push_str("<br>Source crop (x, y, width, height in pixels): ");
            if let Some([x, y, w, h]) = bounds(&attempt["bounds"], width, height) {
                let _ = write!(out, "[{x}, {y}, {w}, {h}]");
            } else {
                out.push_str("unavailable or invalid");
            }
            out.push_str(" · Scale: ");
            if let Some(scale) = number(&attempt["scale"]).filter(|&n| n > 0) {
                let _ = write!(out, "{scale}×");
            } else {
                out.push_str("unavailable or invalid");
            }
            out.push_str("</p>");
            if !plain(&attempt["failure"]).is_empty() {
                out.push_str("<p>Failure: ");
                token(out, &attempt["failure"]);
                out.push_str("</p>");
            }
            if let Some(reading) = attempt["text"].as_str().filter(|s| !s.is_empty()) {
                excerpt(out, reading);
                word_differences(out, &attempt["word_differences"], engine);
                for other in list(&attempt["also_seen_in"])
                    .iter()
                    .filter_map(number)
                    .filter(|n| roles.contains_key(n))
                {
                    let _=write!(out,"<p>Same wording in <a href=\"#item-{other}\">item {other}</a> · not independent verification.</p>");
                }
            } else {
                out.push_str("<p class=\"muted\">No reading reported.</p>");
            }
            out.push_str("</li>");
        }
        out.push_str("</ul>");
    }
    out.push_str("</section>");
}

type NumberedLine<'a> = (u32, &'a str);

struct BandLine<'a> {
    local: NumberedLine<'a>,
    cloud: Option<NumberedLine<'a>>,
    status: &'static str,
    difference: Option<usize>,
    spelling: bool,
    source_window: Option<(u32, [u32; 4])>,
}

#[derive(Default)]
struct CloudAlignment<'a> {
    ready: bool,
    limited: bool,
    spelling_limited: bool,
    simulated: bool,
    differences: usize,
    numeric_differences: Vec<usize>,
    bands: HashMap<u32, Vec<BandLine<'a>>>,
    unplaced: Vec<NumberedLine<'a>>,
    gaps: Vec<gaps::Gap<'a>>,
}

fn numbered_line<'a>(lines: &[&'a str], value: &Value) -> Option<NumberedLine<'a>> {
    let n = number(value)?;
    Some((n, *lines.get(usize::try_from(n.checked_sub(1)?).ok()?)?))
}

fn cloud_alignment<'a>(cloud: Option<&'a Value>, items: &[Item<'a>]) -> CloudAlignment<'a> {
    let mut result = CloudAlignment::default();
    let Some(cloud) = cloud.filter(|c| plain(&c["status"]) == "candidate") else {
        return result;
    };
    let alignment = &cloud["alignment"];
    let v2 = match plain(&alignment["policy"]) {
        "band-lines-v1" => false,
        "band-lines-v2" => true,
        _ => return result,
    };
    result.spelling_limited = v2 && plain(&alignment["spelling"]) == "limit";
    result.limited = plain(&alignment["status"]) == "limit";
    result.ready = plain(&alignment["status"]) == "ready";
    result.simulated = plain(&cloud["mode"]) == "simulation";
    if !result.ready {
        return result;
    }
    let mut source_windows = HashMap::new();
    if v2
        && alignment["source_policy"] == "local-window-v1"
        && alignment["source_status"] == "checked"
    {
        for item in items {
            if item.status == status_index("candidate")
                && matches!(plain(&item.value["role"]), "text" | "writing")
            {
                if let Some(bounds) = item.bounds {
                    source_windows.insert(item.id, bounds);
                }
            }
        }
    }
    let lines: Vec<_> = plain(&cloud["text"]).lines().collect();
    let bands: HashMap<_, _> = list(&alignment["bands"])
        .iter()
        .filter_map(|band| Some((number(&band["item_id"])?, list(&band["lines"]))))
        .collect();
    for item in items
        .iter()
        .filter(|item| plain(&item.value["role"]) == "band")
    {
        let (Some(rows), Some(first)) =
            (bands.get(&item.id), list(&item.value["attempts"]).first())
        else {
            continue;
        };
        let local: Vec<_> = plain(&first["text"]).lines().collect();
        let compared: Vec<_> = rows
            .iter()
            .filter_map(|row| {
                let local = numbered_line(&local, &row["local_line"])?;
                let (status, cloud) = match plain(&row["status"]) {
                    "same" => ("Same", Some(numbered_line(&lines, &row["cloud_line"])?)),
                    "different" => (
                        "Different",
                        Some(numbered_line(&lines, &row["cloud_line"])?),
                    ),
                    "unplaced" if row["cloud_line"].is_null() => ("Unplaced local line", None),
                    _ => return None,
                };
                let difference = (status == "Different").then(|| {
                    result.differences += 1;
                    result.differences
                });
                if let (Some(index), Some((_, other))) = (difference, cloud) {
                    if highlights::numbers_differ(local.1, other) {
                        result.numeric_differences.push(index);
                    }
                }
                let source_window = difference.and_then(|_| {
                    let [bx, by, bw, bh] = item.bounds?;
                    let id = number(&row["source_item_id"])?;
                    let &[x, y, w, h] = source_windows.get(&id)?;
                    (x >= bx && y >= by && x + w <= bx + bw && y + h <= by + bh)
                        .then_some((id, [x, y, w, h]))
                });
                Some(BandLine {
                    local,
                    cloud,
                    status,
                    difference,
                    spelling: v2 && difference.is_some() && plain(&row["basis"]) == "spelling",
                    source_window,
                })
            })
            .collect();
        if !compared.is_empty() {
            result.bands.insert(item.id, compared);
        }
    }
    result.unplaced = list(&alignment["unplaced_cloud_lines"])
        .iter()
        .filter_map(|n| numbered_line(&lines, n))
        .collect();
    result.gaps = gaps::collect(&result, items);
    result
}

fn shared_edges(a: &str, b: &str) -> (usize, usize) {
    fn common(a: impl Iterator<Item = char>, b: impl Iterator<Item = char>) -> usize {
        a.zip(b)
            .take_while(|(a, b)| a == b)
            .map(|(c, _)| c.len_utf8())
            .sum()
    }
    let prefix = common(a.chars(), b.chars());
    (
        prefix,
        common(a[prefix..].chars().rev(), b[prefix..].chars().rev()),
    )
}

fn band_comparison(
    out: &mut String,
    item: &Item<'_>,
    lines: &[BandLine<'_>],
    alignment: &CloudAlignment<'_>,
) {
    let id = item.id;
    let mode = if alignment.simulated {
        " · Simulation (not sent)"
    } else {
        ""
    };
    let _ = write!(out, "<section id=\"cloud-band-{id}\" tabindex=\"-1\"><h4>Cloud line comparison{mode}</h4>\
        <p class=\"muted\">Approximate band alignment only. No winner. <a href=\"#cloud\">Back to cloud summary</a></p>\
        <ul class=\"readings\" role=\"list\">");
    if item.bounds.is_some() {
        let _ = write!(
            out,
            "<li><a href=\"#box-{id}\">Locate band {id} on source</a></li>"
        );
    }
    for row in lines {
        let (n, local) = row.local;
        if let Some(k) = row.difference {
            let _ = write!(out, "<li id=\"cloud-diff-{k}\" tabindex=\"-1\"><p>Difference {k} of {} · Band {id}{mode}", alignment.differences);
            if alignment.numeric_differences.binary_search(&k).is_ok() {
                out.push_str(" · <strong>Check numbers</strong>");
            }
            if item.bounds.is_some() {
                let _ = write!(out, " · <a href=\"#box-{id}\">Locate on source</a>");
            }
            if k < alignment.differences {
                let _ = write!(
                    out,
                    " · <a href=\"#cloud-diff-{}\">Next difference</a>",
                    k + 1
                );
            } else if !alignment.gaps.is_empty() {
                out.push_str(" · <a href=\"#cloud-gap-1\">Review unpaired passages</a>");
            }
            out.push_str(" · <a href=\"#cloud\">Summary</a></p>");
        } else {
            out.push_str("<li>");
        }
        let suggestion = if row.spelling {
            " · Weaker spelling-based suggestion"
        } else {
            ""
        };
        let _ = write!(
            out,
            "<p id=\"band-{id}-line-{n}\" tabindex=\"-1\"><strong>{}</strong>{suggestion} · Local line {n}</p>",
            row.status
        );
        if let Some((n, cloud)) = row.cloud {
            let marks = row
                .difference
                .map(|_| highlights::compare(local, cloud))
                .unwrap_or_default();
            if marks.coarse {
                out.push_str(
                    "<p class=\"muted\">Long line: highlighting one broad difference.</p>",
                );
            }
            marked_excerpt(out, local, &marks.local);
            if let Some((id, [x, y, w, h])) = row.source_window {
                let _ = write!(out, "<figure class=\"line-window\"><div class=\"window-scroll\" tabindex=\"0\" role=\"region\" aria-label=\"Scrollable crop for item {id}\">\
                    <svg class=\"crop\" viewBox=\"{x} {y} {w} {h}\" role=\"img\" \
                    aria-label=\"Original pixels for item {id}\"><use href=\"#source-pixels\"/></svg></div>\
                    <figcaption><label><input type=\"checkbox\"> Enlarge 2×</label> · \
                    <a href=\"#item-{id}\">Local evidence: item {id}</a><br>\
                    Possible local source window, not cloud coordinates.</figcaption></figure>");
            }
            let _ = write!(out, "<p>Cloud line {n}</p>");
            marked_excerpt(out, cloud, &marks.cloud);
        } else {
            excerpt(out, local);
        }
        out.push_str("</li>");
    }
    out.push_str("</ul></section>");
}

fn item_card(
    out: &mut String,
    item: &Item<'_>,
    roles: &HashMap<u32, &str>,
    paths: &[usize],
    width: u32,
    height: u32,
    alignment: &CloudAlignment<'_>,
) {
    let id = item.id;
    let value = item.value;
    let name = role(value);
    let _ = write!(
        out,
        "<li><article class=\"item\" id=\"item-{id}\" tabindex=\"-1\">\
        <header class=\"item-head\"><h3>{id} · {name}</h3>"
    );
    status(out, item.status);
    out.push_str("</header>");
    if item.status == status_index("limit") {
        out.push_str(match plain(&value["limit_reason"]) {
            "crop_pixels" => "<p>Not read: the padded crop exceeds the pixel limit.</p>",
            "comparisons" => "<p>Not read: the page reached its paired-reading limit.</p>",
            _ => "<p>Not read: the page had no remaining batch space for this region.</p>",
        });
    }
    if item.status == status_index("unknown") {
        out.push_str("<p>Reported status: ");
        token(out, &value["status"]);
        out.push_str("</p>");
    }
    out.push_str("<p class=\"muted\">");
    if item.bounds.is_some() {
        let _ = write!(out, "<a href=\"#box-{id}\">Locate item {id} on source</a>");
    } else {
        out.push_str("No source box available");
    }
    if let Some(source) = value["source"].as_u64() {
        let _ = write!(out, " · Source index {source}");
    }
    out.push_str("</p>");
    for tag in list(&value["sensitivity"]) {
        out.push_str("<p>Possible sensitive content: ");
        token(out, tag);
        out.push_str("</p>");
    }
    let context = list(&value["context_ids"]);
    if !context.is_empty() {
        out.push_str(
            "<details class=\"context\"><summary>Related regions</summary><ul class=\"options\">",
        );
        for id in context.iter().filter_map(number) {
            if let Some(name) = roles.get(&id) {
                let _ = write!(out, "<li><a href=\"#item-{id}\">{id} · {name}</a></li>");
            } else {
                let _ = write!(out, "<li>Item {id} not in this report</li>");
            }
        }
        out.push_str("</ul></details>");
    }
    if !paths.is_empty() {
        out.push_str("<p>Paths:");
        for n in paths {
            let _ = write!(out, " <a href=\"#path-{n}\">Path {n}</a>");
        }
        out.push_str("</p>");
    }
    word_differences(out, &item.value["revcity_word_differences"], "RevCity");
    recovery_card(out, item, roles, width, height);
    let attempts = list(&value["attempts"]);
    if attempts.is_empty() {
        out.push_str("<p class=\"muted\">No OCR attempts recorded.</p>");
    } else {
        let title = if attempts.len() > 1 {
            "Competing OCR attempts"
        } else {
            "OCR attempt"
        };
        let _ = write!(
            out,
            "<details open><summary>{title} ({})</summary><ul class=\"readings\" role=\"list\">",
            attempts.len()
        );
        for attempt in attempts {
            out.push_str("<li><h4>");
            if plain(&attempt["engine"]).is_empty() {
                out.push_str("Unknown engine");
            } else {
                token(out, &attempt["engine"]);
            }
            out.push_str("</h4><p>Attempt status: ");
            let index = status_index(plain(&attempt["status"]));
            if STATUSES[index].0 == "unknown" {
                token(out, &attempt["status"]);
            } else {
                status(out, index);
            }
            out.push_str("</p>");
            if !attempt["failure"].is_null() {
                token(out, &attempt["failure"]);
            }
            if let Some(reading) = attempt["text"].as_str() {
                excerpt(out, reading);
            } else {
                out.push_str("<p class=\"muted\">No reading reported.</p>");
            }
            alternatives(out, &attempt["alternatives"]);
            out.push_str("</li>");
        }
        out.push_str("</ul></details>");
    }
    if let Some(lines) = alignment.bands.get(&id) {
        band_comparison(out, item, lines, alignment);
    }
    out.push_str("</article></li>");
}

fn cloud_comparison(out: &mut String, cloud: &Value, alignment: &CloudAlignment<'_>) {
    let status = plain(&cloud["status"]);
    let reason = plain(&cloud["reason"]);
    let mode = plain(&cloud["mode"]);
    out.push_str("<section class=\"panel\" id=\"cloud\"><h2>Cloud comparison</h2>\
                  <p>Qwen4 Max / Alibaba US East via the operator broker. Zero retention is not guaranteed.</p>");
    out.push_str(if alignment.ready {
        "<p class=\"muted\">Cloud text is separate from the local draft. No reading is approved.</p><p>Status: "
    } else {
        "<p class=\"muted\">Independent of the local draft and review items. No reading is approved.</p><p>Status: "
    });
    out.push_str(match status {
        "candidate" => "Candidate only",
        "unread" => "Unread",
        "skipped" => "Skipped",
        "failed" => "Failed",
        "unconfirmed" => "Unconfirmed",
        _ => "Unknown",
    });
    out.push_str("</p><p>Mode: ");
    out.push_str(match mode {
        "live" => "Live",
        "simulation" => "Simulation (not sent)",
        _ => "Not reported",
    });
    out.push_str("</p>");
    if status == "skipped" {
        out.push_str("<p>No dispatch.</p>");
    } else if mode != "simulation" && (status == "unconfirmed" || reason == "unconfirmed") {
        out.push_str("<p class=\"notice\">Attempted but unconfirmed. It may incur a charge. Do not retry.</p>");
    }
    let reason = match reason {
        "protected_context" => "Protected context prevented dispatch.",
        "time_budget" => "Not enough time remained.",
        "attempt_budget" => "The local pass used every attempt.",
        "no_readable_band" => "No readable band was available.",
        "broker_declined" => "The operator broker declined the request.",
        "unconfirmed" => "No confirmation was received.",
        _ => "",
    };
    if !reason.is_empty() {
        let _ = write!(out, "<p>Reason: {reason}</p>");
    }
    if let Some(cost) = cloud["cost_nanousd"].as_u64() {
        let _ = write!(
            out,
            "<p>Reported cost: USD {}.{:09}</p>",
            cost / 1_000_000_000,
            cost % 1_000_000_000
        );
    }
    if alignment.limited {
        out.push_str("<p>Band alignment limit reached. Only raw cloud text is shown.</p>");
    } else if alignment.ready {
        let different = alignment.differences;
        let rows = alignment.bands.values().flatten();
        let local = rows.clone().filter(|row| row.cloud.is_none()).count();
        let spelling = rows.clone().filter(|row| row.spelling).count();
        let windows = rows
            .clone()
            .filter(|row| row.source_window.is_some())
            .count();
        let same = rows.count() - local - different;
        let _ = write!(
            out,
            "<h3>Band alignment summary</h3><p>Approximate band alignment only. No winner. \
            {same} same · {different} different · {local} unplaced local · {} unplaced cloud</p>",
            alignment.unplaced.len()
        );
        if spelling > 0 {
            let _ = write!(
                out,
                "<p>Weaker spelling-based suggestions: {spelling} (included in the difference count).</p>"
            );
        }
        if cloud["alignment"]["source_policy"] == "local-window-v1"
            && cloud["alignment"]["source_status"] == "limit"
        {
            out.push_str(
                "<p>Local window limit reached. Use the original bands to check differences.</p>",
            );
        }
        if windows > 0 {
            let _ = write!(
                out,
                "<p>Differences with a possible local source window: {windows}.</p>"
            );
        }
        if alignment.spelling_limited {
            out.push_str(
                "<p>Spelling pass reached its limit; only word-based matching was used.</p>",
            );
        }
        if alignment.differences > 0 {
            out.push_str("<p><a href=\"#cloud-diff-1\">Review differences</a></p>");
        }
        if !alignment.numeric_differences.is_empty() {
            out.push_str("<p class=\"recovery-links\">Check numbers in paired lines:");
            for n in &alignment.numeric_differences {
                let _ = write!(out, " <a href=\"#cloud-diff-{n}\">Difference {n}</a>");
            }
            out.push_str("</p>");
        }
        gaps::summary(out, &alignment.gaps);
        if !alignment.bands.is_empty() {
            let mut ids: Vec<_> = alignment.bands.keys().copied().collect();
            ids.sort_unstable();
            out.push_str("<p class=\"recovery-links\">Jump to band:");
            for id in ids {
                let differences = alignment.bands[&id]
                    .iter()
                    .filter(|row| row.difference.is_some())
                    .count();
                let _ = write!(
                    out,
                    " <a href=\"#cloud-band-{id}\">Band {id} ({differences} different)</a>"
                );
            }
            out.push_str("</p>");
        }
        if !alignment.unplaced.is_empty() {
            out.push_str("<details><summary>Unplaced cloud lines</summary>");
            for &(n, line) in &alignment.unplaced {
                let _ = write!(out, "<p>Cloud line {n}</p>");
                excerpt(out, line);
            }
            out.push_str("</details>");
        }
        out.push_str("<h3>Raw cloud text</h3>");
    }
    if status == "candidate" {
        if let Some(reading) = cloud["text"].as_str() {
            excerpt(out, reading);
        }
    }
    out.push_str("</section>");
}

pub(super) fn render(png: &[u8], report: &Value, transcript: &str) -> String {
    let cloud = report.get("cloud").filter(|value| value.is_object());
    let width = number(&report["width"]).unwrap_or(1).max(1);
    let height = number(&report["height"]).unwrap_or(1).max(1);
    let mut ids = HashSet::new();
    let items: Vec<_> = list(&report["items"])
        .iter()
        .filter_map(|value| {
            let id = number(&value["id"])?;
            (id > 0 && ids.insert(id)).then(|| Item {
                id,
                bounds: bounds(&value["bounds"], width, height),
                status: status_index(plain(&value["status"])),
                value,
            })
        })
        .collect();
    let alignment = cloud_alignment(cloud, &items);
    let paths = paths(&report["links"], &ids, width, height);
    let roles: HashMap<_, _> = items
        .iter()
        .map(|item| (item.id, role(item.value)))
        .collect();
    let mut path_refs = HashMap::<u32, Vec<usize>>::new();
    for (i, path) in paths.iter().enumerate() {
        path_refs.entry(path.upper).or_default().push(i + 1);
        if path.lower != path.upper {
            path_refs.entry(path.lower).or_default().push(i + 1);
        }
    }
    let mut groups = [const { Vec::new() }; STATUSES.len()];
    for item in &items {
        groups[item.status].push(item);
    }

    let mut out = String::with_capacity(
        png.len()
            .div_ceil(3)
            .saturating_mul(4)
            .saturating_add(CSS.len())
            .saturating_add(transcript.len()),
    );
    // Bind the CSP to the exact embedded stylesheet, not a separately maintained pin.
    let mut css_hash = String::new();
    base64(&mut css_hash, &Sha256::digest(CSS.as_bytes()));
    let _ = write!(out, "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">\
        <meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; \
        style-src 'sha256-{css_hash}'; base-uri 'none'; form-action 'none'\">\
        <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\
        <title>Inkroute · Draft review</title><style>{CSS}</style></head><body>\
        <header class=\"mast\" id=\"top\"><div class=\"shell\"><p class=\"eyebrow\">Inkroute / Offline review</p>\
        <h1>Review required</h1><p>Compare the draft with the source. No reading or path has been approved.</p>\
        <nav aria-label=\"On this page\"><a href=\"#summary\">Summary</a><a href=\"#source\">Source</a>\
        <a href=\"#items\">Review items</a><a href=\"#paths\">Paths</a><a href=\"#draft\">Draft text</a>");
    if cloud.is_some() {
        out.push_str("<a href=\"#cloud\">Cloud comparison</a>");
        if !alignment.gaps.is_empty() {
            out.push_str("<a href=\"#cloud-gap-1\">Unpaired passages</a>");
        }
    }
    let _ = write!(
        out,
        "</nav></div></header>\
        <main class=\"shell\"><section class=\"panel\" id=\"summary\"><h2>Review summary</h2>\
        <p>{} items · {} paths · Layout: ",
        items.len(),
        paths.len()
    );
    if plain(&report["layout"]).is_empty() {
        out.push_str("Not reported");
    } else {
        token(&mut out, &report["layout"]);
    }
    out.push_str("</p>");
    if report["truncated"].as_bool() == Some(true) {
        out.push_str("<p class=\"notice\"><strong>Truncated report.</strong> Some regions or readings may be missing; \
                      absence is not evidence that an area is blank.</p>");
    }
    if !items.is_empty() {
        out.push_str("<p class=\"muted\">Start with disagreements and coverage gaps. Counts link to the first item in each group.</p>\
                      <ul class=\"status-list\" role=\"list\">");
        for (i, group) in groups.iter().enumerate() {
            if let Some(first) = group.first() {
                let _ = write!(out, "<li><a href=\"#item-{}\">", first.id);
                status(&mut out, i);
                let _ = write!(out, " {}</a></li>", group.len());
            }
        }
        out.push_str("</ul>");
    }
    recovery_summary(&mut out, &items);
    out.push_str("</section><div class=\"columns\">");
    source(&mut out, png, width, height, &items, &paths);
    out.push_str("<section id=\"items\"><h2>Review items</h2>");
    if items.is_empty() {
        out.push_str("<p>No review items reported.</p>");
    } else {
        out.push_str("<p class=\"muted\">Grouped by status. Item numbers match the source badges, not reading order.</p>\
                      <ul class=\"cards\" role=\"list\">");
        for item in groups.into_iter().flatten() {
            let refs = path_refs.get(&item.id).map_or(&[][..], Vec::as_slice);
            item_card(&mut out, item, &roles, refs, width, height, &alignment);
        }
        out.push_str("</ul>");
    }
    gaps::render(&mut out, &alignment);
    out.push_str("</section></div><div class=\"columns\"><section class=\"panel\" id=\"paths\"><h2>Reported paths</h2>");
    if paths.is_empty() {
        out.push_str("<p>No paths reported.</p>");
    } else {
        out.push_str("<p class=\"muted\">Visible connection proposals only. They do not establish relationships.</p><ol class=\"path-list\">");
        for (i, path) in paths.iter().enumerate() {
            let (n, upper, lower) = (i + 1, path.upper, path.lower);
            let _ = write!(out, "<li id=\"path-{n}\" tabindex=\"-1\">Upper <a href=\"#item-{upper}\">item {upper}</a> \
                → lower <a href=\"#item-{lower}\">item {lower}</a> · Continuation: ");
            if path.continuation.is_empty() {
                out.push_str("not reported");
            } else {
                out.push_str("<bdi>");
                text(&mut out, path.continuation);
                out.push_str("</bdi>");
            }
            if path.points.len() >= 2 {
                let _ = write!(
                    out,
                    " · <a href=\"#trace-{n}\">Trace path {n} on source</a>"
                );
            }
            out.push_str("</li>");
        }
        out.push_str("</ol>");
    }
    out.push_str("</section>");
    if cloud.is_some() {
        out.push_str("<div>");
    }
    out.push_str("<section class=\"panel\" id=\"draft\"><h2>Draft text</h2>\
                  <p class=\"muted\">Unverified. Check against the image and review items before use.</p>");
    excerpt(&mut out, transcript);
    out.push_str("</section>");
    if let Some(cloud) = cloud {
        cloud_comparison(&mut out, cloud, &alignment);
        out.push_str("</div>");
    }
    out.push_str(
        "</div><footer class=\"muted\">Read-only snapshot · <a href=\"#top\">Back to top</a>\
                  </footer></main></body></html>",
    );
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn base64_handles_all_tail_lengths() {
        for (input, encoded) in [
            (&b""[..], ""),
            (b"f", "Zg=="),
            (b"hi", "aGk="),
            (b"foo", "Zm9v"),
            (b"foob", "Zm9vYg=="),
            (b"\xff\xef\x00", "/+8A"),
        ] {
            let mut out = "data:,".to_owned();
            base64(&mut out, input);
            assert_eq!(&out[6..], encoded);
        }
    }

    #[test]
    fn only_trusted_markup_and_local_links() {
        let hostile =
            "</style><img src=https://example.invalid>\"'&\u{202e}\u{2067}\0\u{85}\t\nnext";
        let report = json!({
            "width": 100, "height": 100, "review_required": true, "truncated": true, "layout": hostile,
            "items": [{"id": 1, "role": "band", "bounds": [0, 0, 20, 10], "status": "candidate",
                       "source": 0, "context_ids": [2], "attempts": [
                           {"engine": hostile, "status": hostile, "text": hostile, "alternatives": {
                               "lines": [{"text": hostile, "mass": 0.2}],
                               "words": [{"text": "greedy word", "candidates": [{"text": hostile, "mass": 0.1}]}],
                               "characters": [{"symbol": "a", "competitors": [{"symbol": hostile, "emission": 0.1}]}]
                           }}]},
                      {"id": 2, "role": "label", "bounds": [2, 20, 30, 10], "status": "disagreement",
                       "attempts": [{"engine": "Engine A", "status": "unread", "text": null},
                                    {"engine": "Engine B", "status": "failed", "text": null}]}],
            "links": [{"upper": 1, "lower": 2, "path": [[2, 3], [4, 20]], "continuation": hostile}]
        });
        let html = render(b"foo", &report, hostile);
        assert!(html.contains("default-src 'none'; img-src data:; style-src 'sha256-"));
        assert_eq!(html.matches("</style>").count(), 1);
        assert!(!html.contains("<img src="));
        assert!(!html.contains(['\u{202e}', '\u{2067}', '\0', '\u{85}', '\t']));
        assert_eq!(
            html.matches(
                "&lt;/style&gt;&lt;img src=https://example.invalid&gt;&quot;&#39;&amp;\
            ⟦U+202E⟧⟦U+2067⟧⟦U+0000⟧⟦U+0085⟧⟦U+0009⟧<br>next"
            )
            .count(),
            9
        );
        assert!(html.contains("data:image/png;base64,Zm9v"));
        assert!(html.contains("id=\"box-1\" href=\"#item-1\""));
        assert!(html.contains("href=\"#box-1\""));
        assert!(html.contains("href=\"#item-2\">2 · Label"));
        assert!(html.contains("id=\"trace-1\" points=\"2,3 4,20\""));
        assert!(html.contains("href=\"#path-1\""));
        assert!(html.contains("href=\"#trace-1\""));
        assert!(html.contains("Truncated report"));
        assert!(html.contains("Competing OCR attempts (2)"));
        assert!(html.contains("Word alternatives (1)"));
        assert!(html.contains("Character alternatives (1)"));
        assert!(html.find("id=\"item-2\"").unwrap() < html.find("id=\"item-1\"").unwrap());
    }

    #[test]
    fn cloud_object_adds_only_a_nav_link_and_a_panel_beside_the_draft() {
        let draft = "local draft";
        let local = render(&[], &json!({}), draft);
        for non_object in [
            json!(null),
            json!(false),
            json!(1),
            json!("live"),
            json!([]),
        ] {
            assert_eq!(render(&[], &json!({"cloud": non_object}), draft), local);
        }
        assert!(!local.contains("id=\"cloud\""));
        let html = render(
            &[],
            &json!({"cloud": {
                "status": "candidate", "reason": null, "mode": "live",
                "cost_nanousd": 12345678_u64, "text": "<img src=x>&\u{202e}\nreading",
                "provider": "untrusted provider", "region": "untrusted region"
            }}),
            draft,
        );
        let link = "<a href=\"#cloud\">Cloud comparison</a>";
        assert!(html.contains(&format!("{link}</nav>")));
        let (before, tail) = html
            .split_once("<section class=\"panel\" id=\"cloud\">")
            .unwrap();
        let (panel, after) = tail.split_once("</section>").unwrap();
        assert!(before.ends_with("</section>"));
        assert!(panel.contains("Qwen4 Max / Alibaba US East via the operator broker"));
        assert!(panel.contains("Zero retention is not guaranteed"));
        assert!(panel
            .contains("Independent of the local draft and review items. No reading is approved."));
        assert!(panel.contains("Status: Candidate only"));
        assert!(panel.contains("Mode: Live"));
        assert!(panel.contains("Reported cost: USD 0.012345678"));
        assert!(panel.contains("&lt;img src=x&gt;&amp;⟦U+202E⟧<br>reading"));
        assert!(!html.contains("<img src=x>"));
        assert!(!html.contains('\u{202e}'));
        assert!(!html.contains("untrusted"));
        let without_cloud = before.replacen(link, "", 1).replacen(
            "<div><section class=\"panel\" id=\"draft\">",
            "<section class=\"panel\" id=\"draft\">",
            1,
        ) + after.strip_prefix("</div>").unwrap();
        assert_eq!(without_cloud, local);
    }

    #[test]
    fn cloud_outcomes_distinguish_dispatch_and_hide_non_candidate_text() {
        for (status, reason, mode, expected, absent) in [
            (
                "skipped",
                "protected_context",
                "live",
                "No dispatch.",
                "may incur a charge",
            ),
            (
                "unread",
                "no_readable_band",
                "live",
                "No readable band was available.",
                "No dispatch.",
            ),
            (
                "skipped",
                "time_budget",
                "live",
                "Not enough time remained.",
                "may incur a charge",
            ),
            (
                "failed",
                "broker_declined",
                "live",
                "The operator broker declined the request.",
                "No dispatch.",
            ),
            (
                "unconfirmed",
                "unconfirmed",
                "live",
                "Attempted but unconfirmed. It may incur a charge. Do not retry.",
                "No dispatch.",
            ),
            (
                "unconfirmed",
                "unconfirmed",
                "simulation",
                "Simulation (not sent)",
                "may incur a charge",
            ),
            (
                "<status>",
                "<reason>",
                "<mode>",
                "Status: Unknown",
                "<reason>",
            ),
        ] {
            let html = render(
                &[],
                &json!({"cloud": {
                    "status": status, "reason": reason, "mode": mode,
                    "text": "hidden cloud text", "cost_nanousd": "not an integer"
                }}),
                "",
            );
            assert!(
                html.contains(expected),
                "{status}/{mode}: missing {expected}"
            );
            assert!(
                !html.contains(absent),
                "{status}/{mode}: unexpected {absent}"
            );
            for hidden in ["hidden cloud text", "Reported cost:", "<status>", "<mode>"] {
                assert!(!html.contains(hidden));
            }
        }
        let html = render(
            &[],
            &json!({"cloud": {
                "status": "candidate", "reason": null, "mode": null, "text": null, "cost_nanousd": null
            }}),
            "",
        );
        assert!(html.contains("Mode: Not reported"));
        assert!(!html.contains("Reported cost:"));
        assert!(!html.contains("Reason:"));
    }

    #[test]
    fn cloud_band_lines_stay_in_their_card_and_preserve_blank_positions() {
        let report = json!({"items": [
            {"id": 1, "role": "band", "attempts": [{"text": "É<界\r\n\r\nlocal"}, {"text": "wrong"}]},
            {"id": 2, "role": "label", "attempts": [{"text": "label"}]}
        ], "cloud": {"status": "candidate", "mode": "simulation", "text": "loose<&\nÉ&界\n\nlast",
            "alignment": {"policy": "band-lines-v1", "status": "ready", "unplaced_cloud_lines": [1, 4, 0, 9],
                "bands": [{"item_id": 1, "lines": [
                    {"local_line": 1, "cloud_line": 2, "status": "different"},
                    {"local_line": 2, "cloud_line": 3, "status": "same"},
                    {"local_line": 3, "cloud_line": null, "status": "unplaced"}
                ]}, {"item_id": 2, "lines": [{"local_line": 1, "cloud_line": 1, "status": "different"}]}]}
        }});
        let html = render(&[], &report, "draft");
        let card = html
            .split_once("id=\"item-1\"")
            .unwrap()
            .1
            .split_once("</article>")
            .unwrap()
            .0;
        let comparison = card.split_once("id=\"cloud-band-1\"").unwrap().1;
        assert!(comparison.contains("Simulation (not sent)") && comparison.contains("No winner"));
        assert!(
            comparison.contains("É<mark>&lt;</mark>界")
                && comparison.contains("É<mark>&amp;</mark>界")
        );
        assert!(
            comparison.contains("Same</strong> · Local line 2")
                && comparison.contains("Cloud line 3")
        );
        assert_eq!(comparison.matches("(empty)").count(), 2);
        assert!(comparison.contains("Unplaced local line</strong> · Local line 3"));
        assert!(!html.contains("cloud-band-2"));
        let panel = html.split_once("id=\"cloud\"").unwrap().1;
        assert!(panel.contains("1 same · 1 different · 1 unplaced local · 2 unplaced cloud"));
        assert!(panel.contains("href=\"#cloud-band-1\"") && panel.contains("Unplaced cloud lines"));
        assert!(panel.contains("loose&lt;&amp;") && panel.contains("Cloud line 4"));
        assert_eq!(shared_edges("é", "éé"), (2, 0));
    }

    #[test]
    fn difference_navigation_crosses_bands_without_linking_past_the_last_pair() {
        let items = [1, 2].map(|id| json!({"id":id,"role":"band","attempts":[{"text":"one"}]}));
        let bands = [1, 2].map(|id| json!({"item_id":id,"lines":[{"local_line":1,"cloud_line":id,"status":"different"}]}));
        let report = json!({"items":items,"cloud":{"status":"candidate","text":"two\nthree",
            "alignment":{"policy":"band-lines-v1","status":"ready","bands":bands}}});
        let html = render(&[], &report, "");
        for id in [1, 2] {
            assert_eq!(html.matches(&format!("id=\"cloud-diff-{id}\"")).count(), 1);
            assert_eq!(
                html.matches(&format!("href=\"#cloud-diff-{id}\"")).count(),
                1
            );
        }
        assert!(!html.contains("#cloud-diff-3"));
    }

    #[test]
    fn cloud_spelling_pairs_are_a_weaker_subset_of_differences() {
        let mut report = json!({"items": [
            {"id": 1, "role": "band", "attempts": [{"text": "one word\ncolur"}]}
        ], "cloud": {"status": "candidate", "text": "one world\ncolour",
            "alignment": {"policy": "band-lines-v1", "status": "ready",
                "bands": [{"item_id": 1, "lines": [
                    {"local_line": 1, "cloud_line": 1, "status": "different"},
                    {"local_line": 2, "cloud_line": 2, "status": "different"}
                ]}]}
        }});
        let v1 = render(&[], &report, "");
        report["cloud"]["alignment"]["spelling"] = json!("limit");
        report["cloud"]["alignment"]["bands"][0]["lines"][1]["basis"] = json!("spelling");
        assert_eq!(render(&[], &report, ""), v1);

        report["cloud"]["alignment"]["policy"] = json!("band-lines-v2");
        report["cloud"]["alignment"]["spelling"] = json!("checked");
        let html = render(&[], &report, "");
        let (first, second) = html.split_once("id=\"cloud-diff-2\"").unwrap();
        assert!(!first.contains("Weaker spelling-based suggestion"));
        assert!(
            second.contains("Different</strong> · Weaker spelling-based suggestion · Local line 2")
        );
        assert!(html.contains("0 same · 2 different · 0 unplaced local · 0 unplaced cloud"));
        assert!(html
            .contains("Weaker spelling-based suggestions: 1 (included in the difference count)."));
        assert!(!html.contains("Spelling pass reached its limit"));

        report["cloud"]["alignment"]["spelling"] = json!("limit");
        report["cloud"]["alignment"]["bands"][0]["lines"][1] =
            json!({"local_line": 2, "cloud_line": null, "status": "unplaced"});
        let html = render(&[], &report, "");
        assert!(
            html.contains("Spelling pass reached its limit; only word-based matching was used.")
        );
        assert!(html.contains("0 same · 1 different · 1 unplaced local"));
        assert!(html.contains("id=\"cloud-diff-1\""));
        assert!(!html.contains("Weaker spelling-based suggestion"));

        report["cloud"]["status"] = json!("failed");
        let failed = render(&[], &report, "");
        report["cloud"]["alignment"] = Value::Null;
        assert_eq!(failed, render(&[], &report, ""));
    }

    #[test]
    fn cloud_differences_show_only_valid_local_source_windows() {
        let mut report = json!({"width": 30, "height": 30, "items": [
            {"id": 1, "role": "band", "bounds": [2, 3, 20, 20],
             "attempts": [{"text": "local\nsame\nloose"}]},
            {"id": 2, "role": "writing", "status": "candidate", "bounds": [4, 5, 6, 7]},
            {"id": 3, "role": "text", "status": "candidate", "bounds": [20, 5, 3, 7]},
            {"id": 4, "role": "text", "status": "candidate", "bounds": [4, 5, 0, 7]},
            {"id": 5, "role": "text", "status": "unread", "bounds": [4, 5, 6, 7]},
            {"id": 6, "role": "label", "status": "candidate", "bounds": [4, 5, 6, 7]}
        ], "cloud": {"status": "candidate", "text": "cloud\nsame", "alignment": {
            "policy": "band-lines-v2", "status": "ready", "source_policy": "local-window-v1", "source_status":"checked",
            "bands": [{"item_id": 1, "lines": [
                {"local_line": 1, "cloud_line": 1, "status": "different"},
                {"local_line": 2, "cloud_line": 2, "status": "same", "source_item_id": 2},
                {"local_line": 3, "status": "unplaced", "source_item_id": 2}
            ]}]
        }}});
        let baseline = render(&[], &report, "");
        assert!(!baseline.contains("class=\"crop\""));
        assert!(!baseline.contains("possible local source window"));
        for id in [1, 3, 4, 5, 6, 99] {
            report["cloud"]["alignment"]["bands"][0]["lines"][0]["source_item_id"] = json!(id);
            assert_eq!(render(&[], &report, ""), baseline, "item {id}");
        }
        report["cloud"]["alignment"]["bands"][0]["lines"][0]["source_item_id"] = json!(2);
        let html = render(&[], &report, "");
        let (before, difference) = html.split_once("id=\"cloud-diff-1\"").unwrap();
        let row = difference.split_once("</li>").unwrap().0;
        assert!(row.contains("class=\"crop\" viewBox=\"4 5 6 7\""));
        assert!(row.contains("Enlarge 2×"));
        assert!(row.contains("<use href=\"#source-pixels\"/>"));
        assert!(row.contains("Possible local source window, not cloud coordinates."));
        assert!(row.contains("href=\"#item-2\">Local evidence: item 2</a>"));
        assert!(row.contains("href=\"#box-1\">Locate on source</a>"));
        assert!(before.contains("href=\"#box-1\">Locate band 1 on source</a>"));
        assert!(html.contains("href=\"#cloud-band-1\">Band 1 (1 different)</a>"));
        assert_eq!(html.matches("class=\"crop\"").count(), 1);
        assert!(html.contains("Differences with a possible local source window: 1."));

        report["cloud"]["alignment"]["source_status"] = json!("limit");
        let limited = render(&[], &report, "");
        assert!(limited.contains("Local window limit reached"));
        assert!(!limited.contains("class=\"crop\""));
        report["cloud"]["alignment"]["source_status"] = json!("checked");
        report["cloud"]["alignment"]["policy"] = json!("band-lines-v1");
        assert_eq!(render(&[], &report, ""), baseline);
        report["cloud"]["alignment"]["policy"] = json!("band-lines-v2");
        report["cloud"]["alignment"]
            .as_object_mut()
            .unwrap()
            .remove("source_policy");
        assert_eq!(render(&[], &report, ""), baseline);
    }

    #[test]
    fn cloud_alignment_limit_is_raw_only_and_non_candidates_ignore_alignment() {
        let mut report = json!({"cloud": {"status": "candidate", "text": "raw<&",
            "alignment": {"policy": "band-lines-v1", "status": "limit", "unplaced_cloud_lines": [1]}
        }});
        let html = render(&[], &report, "");
        assert!(html.contains("Band alignment limit reached") && html.contains("raw&lt;&amp;"));
        assert!(!html.contains("cloud-band-") && !html.contains("Unplaced cloud lines"));
        report["cloud"]["status"] = json!("failed");
        report["cloud"]["alignment"]["status"] = json!("ready");
        let failed = render(&[], &report, "");
        report["cloud"]["alignment"] = Value::Null;
        assert_eq!(failed, render(&[], &report, ""));
    }

    #[test]
    fn recovery_triage_links_to_unverified_readings_without_changing_primary_status() {
        let hostile = "<script>\"&\u{202e}";
        let report = json!({"width": 20, "height": 20, "items": [
            {"id": 1, "status": "unread", "bounds": [2, 3, 4, 5],
             "attempts": [{"engine": "Primary OCR", "status": "unread", "text": null}],
             "recovery": {"status": "disagreement", "reason": hostile,
                "context_ids": [2, 2, 1, 99, hostile], "attempts": [
                    {"engine": "apple_vision", "status": "candidate", "text": "first proposal",
                     "preparation": "padded", "bounds": [0, 1, 20, 19], "scale": 2},
                    {"engine": hostile, "status": "candidate", "text": hostile,
                     "preparation": hostile, "bounds": [1, 2, 4, 5], "scale": 1},
                    {"engine": "apple_vision", "status": "failed", "text": null, "failure": hostile,
                     "preparation": "tight", "bounds": [4294967295_u32, 0, 1, 1], "scale": -1}
                ]}},
            {"id": 2, "role": "label", "status": "unread", "recovery": {"status": "candidate"}},
            {"id": 3, "status": "unread", "recovery": {"status": "candidate"}},
            {"id": 4, "status": "unread", "recovery": {"status": "skipped"}},
            {"id": 5, "status": "unread", "recovery": {"status": "failed"}},
            {"id": 6, "status": "unread", "recovery": {"status": "unread"}}
        ]});
        let html = render(&[], &report, "");
        assert!(html.contains("id=\"box-1\" href=\"#item-1\" aria-label=\"Item 1: Unread\""));
        assert!(html.contains("<span class=\"status unread\">Unread</span> 6</a>"));
        assert!(html.contains("<summary>OCR attempt (1)</summary>"));
        assert!(html.contains("<h4><bdi class=\"token\">Primary OCR</bdi></h4>"));
        assert!(html.contains("Candidate readings (2)"));
        for id in 1..=6 {
            assert!(html.contains(&format!("href=\"#recovery-{id}\"")));
            assert!(html.contains(&format!("id=\"recovery-{id}\"")));
        }
        assert!(html.contains("Broader context may refer to different words"));
        assert!(html.contains("No reading is selected or approved"));
        assert!(html.contains("Apple Vision</strong> · Candidate only"));
        assert!(html.contains("Unknown engine</strong> · Candidate only"));
        assert!(html.contains("Apple Vision</strong> · Failed"));
        assert!(html.contains("Original crop before enhancement"));
        assert!(!html.contains("Automatic handwriting second opinion"));
        assert!(html.contains("first proposal"));
        assert!(html.contains("[0, 1, 20, 19] · Scale: 2×"));
        assert!(html.contains("unavailable or invalid · Scale: unavailable or invalid"));
        assert!(!html.contains("4294967295"));
        assert_eq!(html.matches("href=\"#item-2\">2 · Label").count(), 1);
        assert!(!html.contains("href=\"#item-99\""));
        assert!(html.contains("Item 99 not in this report"));
        assert_eq!(html.matches("&lt;script&gt;&quot;&amp;⟦U+202E⟧").count(), 4);
        assert!(!html.contains("<script"));
        assert!(!html.contains('\u{202e}'));
    }

    #[test]
    fn highlights_only_different_text_and_escapes_it() {
        let mut out = String::new();
        word_differences(
            &mut out,
            &json!([{"position":2,"vision":"É<y","other":"É&y","common_prefix_bytes":2,"common_suffix_bytes":1}]),
            "RevCity",
        );
        assert!(out.contains("É<mark>&lt;</mark>y"));
        assert!(out.contains("É<mark>&amp;</mark>y"));
    }

    #[test]
    fn handwriting_second_opinion_preserves_original_readings_for_comparison() {
        let report = json!({"width": 20, "height": 20, "items": [
            {"id": 1, "status": "disagreement", "bounds": [2, 3, 4, 5], "attempts": [
                {"engine": "reader A", "status": "candidate", "text": "original A"},
                {"engine": "reader B", "status": "candidate", "text": "original B"}
            ], "recovery": {"status": "candidate", "attempts": [
                {"engine": "trocr_small_handwritten", "status": "candidate", "text": "<script>",
                 "preparation": "primary-padded-v1", "scale": 1, "bounds": [2, 3, 4, 5],
                 "trigger": "reader_disagreement"}
            ]}}
        ]});
        let html = render(&[], &report, "original draft");
        assert!(html.contains("aria-label=\"Item 1: Disagreement\""));
        assert!(html.contains("Candidate readings (1)"));
        assert!(html.contains("TrOCR small handwritten</strong> · Candidate only"));
        assert!(html.contains("The original line readers disagreed."));
        assert!(html.contains("TrOCR may invent fluent text even from blank areas."));
        assert!(html.contains("No reading is selected or approved."));
        assert!(html.contains("Original crop before padding"));
        assert!(html.contains("primary-padded-v1</bdi>"));
        assert!(html.contains("[2, 3, 4, 5] · Scale: 1×"));
        assert!(!html.contains("<script>"));
        let (recovery, originals) = html
            .split_once("<summary>Competing OCR attempts (2)")
            .unwrap();
        assert!(recovery.contains("&lt;script&gt;"));
        assert!(originals.contains("original A") && originals.contains("original B"));
        assert!(originals.contains("original draft"));
        assert!(!originals.contains("&lt;script&gt;"));
    }

    #[test]
    fn failed_handwriting_second_opinion_explains_band_mismatch() {
        let report = json!({"items": [
            {"id": 1, "status": "candidate", "recovery": {"status": "failed", "attempts": [
                {"engine": "trocr_small_handwritten", "status": "failed", "failure": "<failed>",
                 "trigger": "band_mismatch"}
            ]}}
        ]});
        let html = render(&[], &report, "");
        assert!(html.contains("Failed (1)"));
        assert!(html.contains("TrOCR small handwritten</strong> · Failed"));
        assert!(html.contains("The line’s words did not match the overlapping broader reading."));
        assert!(html.contains("&lt;failed&gt;"));
        assert!(html.contains("No reading reported."));
    }

    #[test]
    fn historical_handwriting_comparison_does_not_require_disagreement() {
        let report = json!({"width": 20, "height": 20, "items": [
            {"id": 1, "role": "writing", "status": "candidate", "bounds": [2, 3, 4, 5],
             "attempts": [{"engine": "apple_vision", "status": "candidate", "text": "old ink"}],
             "recovery": {"status": "candidate", "attempts": [
                {"engine": "aps_trocr_18c_obb", "status": "candidate", "text": "old inn",
                 "preparation": "primary-padded-v1", "scale": 1, "bounds": [2, 3, 4, 5],
                 "trigger": "historical_line", "word_differences": [
                    {"position": 2, "vision": "ink", "other": "inn",
                     "common_prefix_bytes": 2, "common_suffix_bytes": 0}
                 ]}
             ]}},
            {"id": 2, "role": "writing", "status": "candidate",
             "recovery": {"status": "skipped", "reason": "batch_pixels", "attempts": []}}
        ]});
        let html = render(&[], &report, "old ink");
        let (recovery, originals) = html
            .split_once("<summary>OCR attempt (1)</summary>")
            .unwrap();
        assert!(recovery.contains("aria-label=\"Item 1: Candidate only\""));
        assert!(recovery.contains("APS historical TrOCR</strong> · Candidate only"));
        assert!(recovery.contains("reader disagreement is not required"));
        assert!(recovery.contains("may invent or repeat text. Check the original image"));
        assert!(recovery.contains("No reading is selected or approved."));
        assert!(recovery.contains("Original crop before padding"));
        assert!(recovery.contains("primary-padded-v1</bdi>"));
        assert!(recovery.contains("[2, 3, 4, 5] · Scale: 1×"));
        assert!(recovery.contains("Different words · Vision / APS historical TrOCR"));
        assert!(recovery.contains("in<mark>k</mark></bdi> / <bdi>in<mark>n</mark>"));
        assert!(recovery.contains("old inn"));
        assert!(originals.contains("<h4><bdi class=\"token\">apple_vision</bdi></h4>"));
        assert!(originals.contains("old ink"));
        assert!(!originals.contains("old inn"));
        assert!(html.contains("Skipped (1)"));
        assert!(html
            .contains("Reason: The remaining batch pixel budget was too small for another crop."));
    }

    #[test]
    fn deferred_comparison_links_to_the_covering_item_not_a_replacement_reading() {
        let report = json!({"width":200,"height":40,"items":[
            {"id":1,"role":"text","status":"candidate","bounds":[10,10,70,15],
             "recovery":{"status":"skipped","reason":"comparison_budget","deferred_for_item_id":2}},
            {"id":2,"role":"writing","status":"candidate","bounds":[0,0,190,35],
             "recovery":{"status":"failed","attempts":[{"engine":"aps_trocr_18c_obb","status":"failed"}]} },
            {"id":3,"role":"text","status":"candidate","bounds":[90,10,60,15],
             "recovery":{"status":"skipped","reason":"comparison_budget","deferred_for_item_id":99}}
        ]});
        let html = render(&[], &report, "");
        assert!(html.contains("href=\"#item-2\">Compare item 2</a>"));
        assert!(html.contains("id=\"item-2\""));
        assert!(!html.contains("href=\"#item-99\""));
        assert!(html.contains("No handwriting comparison slots remained."));
    }

    #[test]
    fn after_line_comparisons_note_requires_a_label_and_boolean_true() {
        let note = "The label’s visual retry was scheduled after handwriting comparisons to share a limited budget. \
                    This note describes scheduling only.";
        let mut report = json!({"items": [
            {"id": 1, "role": "label", "status": "unread", "recovery": {"status": "skipped"}}
        ]});
        assert!(!render(&[], &report, "").contains(note));
        for flag in [json!(false), json!(null), json!("true"), json!(1)] {
            report["items"][0]["recovery"]["after_line_comparisons"] = flag;
            assert!(!render(&[], &report, "").contains(note));
        }
        report["items"][0]["recovery"]["after_line_comparisons"] = json!(true);
        let html = render(&[], &report, "");
        assert!(html.contains(note));
        assert!(html.contains("No recovery attempts recorded."));
        assert!(!html.contains("two lines with primary readings"));

        report["items"][0]["role"] = json!("writing");
        assert!(!render(&[], &report, "").contains(note));
    }

    #[test]
    fn straddled_label_links_to_both_lines_without_claiming_comparison() {
        let report = json!({"items": [
            {"id": 1, "role": "label", "status": "unread",
             "recovery": {"status": "skipped", "straddled_line_ids": [2, 3]}},
            {"id": 2, "role": "writing", "status": "candidate",
             "attempts": [{"status": "candidate", "text": "first line"}]},
            {"id": 3, "role": "writing", "status": "candidate",
             "attempts": [{"status": "candidate", "text": "second line"}]}
        ]});
        let html = render(&[], &report, "");
        let recovery = html.split_once("id=\"recovery-1\"").unwrap().1;
        let recovery = recovery.split_once("</section>").unwrap().0;
        assert!(recovery.contains(
            "visual retry was scheduled after handwriting comparisons because it overlaps \
            two lines with primary readings"
        ));
        assert!(
            recovery.contains("<a href=\"#item-2\">item 2</a> and <a href=\"#item-3\">item 3</a>")
        );
        assert!(recovery.contains(
            "This does not mean either line was compared or that the label contains the same words."
        ));
        assert!(recovery.contains("No recovery attempts recorded."));
    }

    #[test]
    fn straddled_line_note_requires_a_label_and_two_distinct_writing_cards() {
        let mut report = json!({"items": [
            {"id": 1, "role": "label", "status": "unread", "recovery": {"status": "skipped"}},
            {"id": 2, "role": "writing", "status": "candidate"},
            {"id": 3, "role": "writing", "status": "candidate"},
            {"id": 4, "role": "text", "status": "candidate"}
        ]});
        assert!(!render(&[], &report, "").contains("visual retry was scheduled"));
        for pair in [
            json!(null),
            json!([2]),
            json!([2, 3, 4]),
            json!([2, 2]),
            json!([2, 4]),
            json!([2, 99]),
            json!([2, "<script>"]),
        ] {
            report["items"][0]["recovery"]["straddled_line_ids"] = pair;
            let html = render(&[], &report, "");
            assert!(!html.contains("visual retry was scheduled"));
            assert!(!html.contains("href=\"#item-99\""));
            assert!(!html.contains("<script>"));
        }
        report["items"][0]["role"] = json!("text");
        report["items"][0]["recovery"]["straddled_line_ids"] = json!([2, 3]);
        assert!(!render(&[], &report, "").contains("visual retry was scheduled"));
    }

    #[test]
    fn empty_recovery_data_has_no_dead_links() {
        let report = json!({"items": [
            {"id": 1, "status": "unread"},
            {"id": 2, "status": "unread", "recovery": null},
            {"id": 3, "status": "unread", "recovery": []}
        ]});
        let html = render(&[], &report, "");
        assert!(!html.contains("id=\"recovery-"));
        assert!(!html.contains("href=\"#recovery-"));

        let report = json!({"items": [{"id": 1, "status": "unread", "recovery": {
            "status": "skipped", "reason": null, "attempts": [], "context_ids": []
        }}]});
        let html = render(&[], &report, "");
        assert!(html.contains("<strong>Skipped</strong> · Original status unchanged."));
        assert!(html.contains("No recovery attempts recorded."));
        assert!(!html.contains("Nearby regions:"));
        assert!(!html.contains("<p>Reason:"));
    }

    #[test]
    fn missing_or_invalid_geometry_does_not_make_dead_source_links() {
        let report = json!({"width": 10, "height": 10, "items": [
            {"id": 1, "bounds": [9, 9, 2, 2], "status": "limit", "context_ids": [3]},
            {"id": 1, "bounds": [0, 0, 5, 5]},
            {"id": "<bad>"}
        ], "links": [{"upper": 1, "lower": 3, "path": [[0, 0], [5, 5]]}]});
        let html = render(&[], &report, "");
        assert!(html.contains("Limit reached"));
        assert!(html.contains("Item 3 not in this report"));
        assert!(html.contains("No paths reported"));
        assert!(html.contains("No source box available"));
        assert!(!html.contains("#box-1"));
        assert_eq!(html.matches("id=\"item-1\"").count(), 1);
    }
}
