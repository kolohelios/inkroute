//! Separate, bounded APS historical line model. All inputs are re-created
//! from primary frames, never from text or reference boxes.
use super::Item;
use crate::execution::{Abort, Frame};
use crate::Failure;
use serde::Deserialize;

pub(super) const MAX_LINES: usize = 12;
pub(super) const ENGINE: &str = "aps_trocr_18c_obb";

pub(super) fn eligible(i: &Item) -> bool {
    let [_, _, w, h] = i.bounds;
    let pad = 2 * crate::execution::PADDING as usize;
    (i.role == "writing" || (i.role == "text" && (i.mixed_line || i.cursive)))
        && matches!(i.status, "candidate" | "disagreement")
        && w >= h
        && w + pad <= 16 * (h + pad)
        && i.text()
            .is_some_and(|s| s.chars().filter(|c| c.is_alphabetic()).take(4).count() == 4)
}

pub(super) fn encode(frames: &[Frame]) -> Result<Vec<u8>, Abort> {
    if !(1..=MAX_LINES).contains(&frames.len()) {
        return Err(Abort::AttemptLimit);
    }
    let mut data = b"APS1".to_vec();
    data.extend_from_slice(&(frames.len() as u32).to_be_bytes());
    let mut remaining = crate::MAX_PIXELS;
    for frame in frames {
        remaining = remaining
            .checked_sub(frame.pixels.len())
            .ok_or(Abort::InvalidCrop)?;
        data.extend_from_slice(b"INK1");
        data.extend_from_slice(&frame.width.to_be_bytes());
        data.extend_from_slice(&frame.height.to_be_bytes());
        data.extend_from_slice(&frame.pixels);
    }
    Ok(data)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reply {
    version: u8,
    readings: Vec<Line>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Line {
    text: serde_json::Value,
}

type Outcome = Result<Option<String>, Failure>;

pub(super) fn decode(bytes: &[u8], count: usize) -> Result<Vec<Outcome>, Abort> {
    // Serde also accepts positional arrays for structs. Require the wire
    // object's shape, including explicit null for a failed reading.
    let shape: serde_json::Value =
        serde_json::from_slice(bytes).map_err(|_| Abort::InvalidReport)?;
    if !shape["readings"]
        .as_array()
        .is_some_and(|a| a.len() == count && a.iter().all(|v| v.is_object()))
    {
        return Err(Abort::InvalidReport);
    }
    let reply: Reply = serde_json::from_slice(bytes).map_err(|_| Abort::InvalidReport)?;
    if reply.version != 1 {
        return Err(Abort::InvalidReport);
    }
    reply
        .readings
        .into_iter()
        .map(|line| match line.text {
            serde_json::Value::Null => Ok(Err(Failure::Failed)),
            serde_json::Value::String(t) if t.contains(['\n', '\r', '\u{2028}', '\u{2029}']) => {
                Ok(Err(Failure::Malformed))
            }
            serde_json::Value::String(t) => Ok(Ok((!t.is_empty()).then_some(t))),
            _ => Err(Abort::InvalidReport),
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn requires_localized_nonempty_evidence() {
        let mut items = vec![];
        super::super::regions::add(&mut items, "writing", 1, [0, 0, 200, 40]);
        let i = &mut items[0];
        i.status = "candidate";
        i.attempts.push(json!({"text":"Ink Lane"}));
        assert!(eligible(i));
        i.role = "text";
        assert!(!eligible(i));
        i.compare = true;
        assert!(!eligible(i)); // Unknown script or a grid cell alone is insufficient.
        i.mixed_line = true;
        assert!(eligible(i));
        i.status = "failed";
        assert!(!eligible(i));
        i.status = "candidate";
        i.role = "band";
        assert!(!eligible(i));
        i.role = "writing";
        i.attempts[0]["text"] = json!("X 1884");
        assert!(!eligible(i));
    }
    #[test]
    fn framed_batch_limits_apply_to_the_whole_dispatch() {
        let frame = || Frame {
            bounds: [0, 0, 2, 1],
            width: 2,
            height: 1,
            pixels: vec![41, 42],
        };
        assert_eq!(
            encode(&[frame()]).unwrap(),
            b"APS1\0\0\0\x01INK1\0\0\0\x02\0\0\0\x01)*"
        );
        assert!(encode(&[]).is_err());
        let frames: Vec<_> = (0..=MAX_LINES).map(|_| frame()).collect();
        assert!(encode(&frames[..MAX_LINES]).is_ok());
        assert!(encode(&frames).is_err());
        let full = Frame {
            bounds: [0, 0, 2048, 2048],
            width: 2048,
            height: 2048,
            pixels: vec![255; crate::MAX_PIXELS],
        };
        assert!(encode(&[frame(), full]).is_err());
    }

    #[test]
    fn batch_preserves_order_and_rejects_ambiguous_replies() {
        let good = br#"{"version":1,"readings":[{"text":"abc"},{"text":null},{"text":""}]}"#;
        assert_eq!(
            decode(good, 3).unwrap(),
            [Ok(Some("abc".to_owned())), Err(Failure::Failed), Ok(None)]
        );
        assert!(decode(good, 2).is_err());
        for bad in [
            r#"[1,[{"text":"a"}]]"#,
            r#"{"version":1,"readings":[["abc"]]}"#,
            r#"{"version":1,"readings":[{"text":"a","text":"b"}]}"#,
            r#"{"version":1,"readings":[{}]}"#,
        ] {
            assert!(decode(bad.as_bytes(), 1).is_err());
        }
    }
}
