use crate::Failure;
use serde::Deserialize;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reply {
    version: u8,
    status: String,
    // Require the field even when its value is null.
    #[serde(deserialize_with = "Deserialize::deserialize")]
    text: Option<String>,
}

pub(super) fn decode(bytes: &[u8]) -> Result<Option<String>, Failure> {
    // Serde also accepts a positional array for a struct.
    if bytes.iter().find(|b| !b.is_ascii_whitespace()) != Some(&b'{') {
        return Err(Failure::Malformed);
    }
    let reply: Reply = serde_json::from_slice(bytes).map_err(|_| Failure::Malformed)?;
    match (reply.version, reply.status.as_str(), reply.text) {
        (1, "text", Some(text)) if !text.is_empty() => Ok(Some(text)),
        (1, "no_text", None) => Ok(None),
        (1, "unavailable", None) => Err(Failure::Unavailable),
        (1, "timeout", None) => Err(Failure::Timeout),
        (1, "truncated", None) => Err(Failure::Truncated),
        (1, "failed", None) => Err(Failure::Failed),
        (1, "cancelled", None) => Err(Failure::Cancelled),
        (1, "malformed", None) => Err(Failure::Malformed),
        _ => Err(Failure::Malformed),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decodes_null_statuses() {
        for (status, expected) in [
            ("no_text", Ok(None)),
            ("unavailable", Err(Failure::Unavailable)),
            ("timeout", Err(Failure::Timeout)),
            ("truncated", Err(Failure::Truncated)),
            ("failed", Err(Failure::Failed)),
            ("cancelled", Err(Failure::Cancelled)),
            ("malformed", Err(Failure::Malformed)),
        ] {
            let json = format!(r#"{{"version":1,"status":"{status}","text":null}}"#);
            assert_eq!(decode(json.as_bytes()), expected, "{status}");
        }
    }

    #[test]
    fn preserves_text_verbatim() {
        let json =
            " \n{\"text\":\" e\\u0301 漢 \\uD83D\\uDE00\\n\",\"status\":\"text\",\"version\":1}\n";
        assert_eq!(
            decode(json.as_bytes()),
            Ok(Some(" e\u{0301} 漢 😀\n".into()))
        );
        assert_eq!(
            decode(br#"{"version":1,"status":"text","text":" "}"#),
            Ok(Some(" ".into()))
        );
    }

    #[test]
    fn rejects_malformed_replies() {
        let cases: &[&[u8]] = &[
            b"",
            b"null",
            br#"[1,"no_text",null]"#,
            br#"{"status":"no_text","text":null}"#,
            br#"{"version":1,"text":null}"#,
            br#"{"version":1,"status":"no_text"}"#,
            br#"{"version":1,"status":"no_text","text":null,"extra":0}"#,
            br#"{"version":1,"version":1,"status":"no_text","text":null}"#,
            br#"{"version":1,"status":"no_text","status":"no_text","text":null}"#,
            br#"{"version":1,"status":"no_text","text":null,"te\u0078t":null}"#,
            br#"{"version":2,"status":"no_text","text":null}"#,
            br#"{"version":1.0,"status":"no_text","text":null}"#,
            br#"{"version":1e0,"status":"no_text","text":null}"#,
            br#"{"version":true,"status":"no_text","text":null}"#,
            br#"{"version":"1","status":"no_text","text":null}"#,
            br#"{"version":1,"status":"unknown","text":null}"#,
            br#"{"version":1,"status":1,"text":null}"#,
            br#"{"version":1,"status":{"no_text":null},"text":null}"#,
            br#"{"version":1,"status":"text","text":null}"#,
            br#"{"version":1,"status":"text","text":""}"#,
            br#"{"version":1,"status":"text","text":[65]}"#,
            br#"{"version":1,"status":"no_text","text":""}"#,
            br#"{"version":1,"status":"timeout","text":"partial"}"#,
            br#"{"version":1,"status":"text","text":"\uD800"}"#,
            br#"{"version":1,"status":"text","text":"\uDC00"}"#,
            b"{\"version\":1,\"status\":\"text\",\"text\":\"\xff\"}",
            br#"{"version":1,"status":"no_text","text":null"#,
            br#"{"version":1,"status":"no_text","text":null} {}"#,
        ];
        for &json in cases {
            assert_eq!(
                decode(json),
                Err(Failure::Malformed),
                "{:?}",
                String::from_utf8_lossy(json)
            );
        }
    }
}
