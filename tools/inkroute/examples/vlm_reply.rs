//! Evaluation-only validator. Accepted readings are for review, not inference or scoring.
#![forbid(unsafe_code)]
#![cfg_attr(not(test), deny(clippy::unwrap_used))]

use serde::de::{self, value::MapAccessDeserializer, MapAccess, Visitor};
use serde::{Deserialize, Deserializer, Serialize};
use std::collections::{btree_map::Entry, BTreeMap};
use std::fmt;
use std::io::{self, Read, Write};
use std::process::ExitCode;

const MAX_REPLY_BYTES: usize = 16_384;
const MAX_FIELD_BYTES: usize = 256;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Envelope {
    document_type: DocumentType,
    records: Vec<Record>,
}

#[derive(Deserialize, Serialize)]
#[serde(try_from = "String", rename_all = "snake_case")]
enum DocumentType {
    Census,
    Registration,
    Marriage,
    Unknown,
}

impl TryFrom<String> for DocumentType {
    type Error = &'static str;

    fn try_from(value: String) -> Result<Self, Self::Error> {
        match value.as_str() {
            "census" => Ok(Self::Census),
            "registration" => Ok(Self::Registration),
            "marriage" => Ok(Self::Marriage),
            "unknown" => Ok(Self::Unknown),
            _ => Err("unknown document type"),
        }
    }
}

#[derive(Clone, Copy, Deserialize, Eq, Ord, PartialEq, PartialOrd, Serialize)]
#[serde(rename_all = "snake_case")]
enum Field {
    Name,
    BirthDate,
    Address,
    Occupation,
    #[serde(rename = "spouse_1")]
    Spouse1,
    #[serde(rename = "spouse_2")]
    Spouse2,
    MarriageDate,
    MarriagePlace,
}

#[derive(Serialize)]
#[serde(transparent)]
struct Record(BTreeMap<Field, Option<String>>);

impl<'de> Deserialize<'de> for Record {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct RecordVisitor;

        impl<'de> Visitor<'de> for RecordVisitor {
            type Value = Record;

            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("a record object")
            }

            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Record, A::Error> {
                let mut fields = BTreeMap::new();
                while let Some(key) = map.next_key()? {
                    match fields.entry(key) {
                        Entry::Vacant(entry) => {
                            entry.insert(map.next_value()?);
                        }
                        Entry::Occupied(_) => return Err(de::Error::custom("duplicate field")),
                    }
                }
                Ok(Record(fields))
            }
        }

        deserializer.deserialize_map(RecordVisitor)
    }
}

impl Envelope {
    fn is_valid(&self) -> bool {
        use Field::*;

        // Keep these slices in Field order for comparison with the map keys.
        let (limit, fields): (_, &[Field]) = match self.document_type {
            DocumentType::Census => (8, &[Name, BirthDate]),
            DocumentType::Registration => (1, &[Name, BirthDate, Address, Occupation]),
            DocumentType::Marriage => (1, &[Spouse1, Spouse2, MarriageDate, MarriagePlace]),
            DocumentType::Unknown => (0, &[]),
        };
        self.records.len() <= limit
            && self.records.iter().all(|record| {
                let mut readings = record.0.values().flatten().peekable();
                record.0.keys().copied().eq(fields.iter().copied())
                    && readings.peek().is_some()
                    && readings.all(|text| {
                        text.len() <= MAX_FIELD_BYTES
                            && !text.trim().is_empty()
                            && !text.chars().any(|c| {
                                c.is_control()
                                    || matches!(c, '\u{061c}' | '\u{200e}' | '\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
                            })
                    })
            })
    }
}

fn parse_reply(bytes: &[u8]) -> Result<Envelope, serde_json::Error> {
    struct EnvelopeVisitor;

    impl<'de> Visitor<'de> for EnvelopeVisitor {
        type Value = Envelope;

        fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
            f.write_str("an envelope object")
        }

        fn visit_map<A: MapAccess<'de>>(self, map: A) -> Result<Envelope, A::Error> {
            Envelope::deserialize(MapAccessDeserializer::new(map))
        }
    }

    // Ask for a map explicitly; Serde's derived structs can otherwise accept arrays.
    let mut deserializer = serde_json::Deserializer::from_slice(bytes);
    let envelope = deserializer.deserialize_map(EnvelopeVisitor)?;
    deserializer.end()?;
    Ok(envelope)
}

fn validated_reply(input: impl Read) -> Option<Vec<u8>> {
    let mut bytes = Vec::new();
    // One extra byte distinguishes an exact-limit reply ending at EOF from overflow.
    input
        .take(MAX_REPLY_BYTES as u64 + 1)
        .read_to_end(&mut bytes)
        .ok()?;
    if bytes.len() > MAX_REPLY_BYTES {
        return None;
    }
    let envelope = parse_reply(&bytes).ok()?;
    if !envelope.is_valid() {
        return None;
    }
    let mut output = serde_json::to_vec(&envelope).ok()?;
    output.push(b'\n');
    Some(output)
}

fn main() -> ExitCode {
    if std::env::args_os().nth(1).is_none() {
        if let Some(output) = validated_reply(io::stdin().lock()) {
            let mut stdout = io::stdout().lock();
            if stdout
                .write_all(&output)
                .and_then(|()| stdout.flush())
                .is_ok()
            {
                return ExitCode::SUCCESS;
            }
        }
    }
    let _ = writeln!(io::stderr().lock(), "vlm: invalid reply");
    ExitCode::from(2)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn check(input: &str) -> Option<String> {
        validated_reply(input.as_bytes()).map(|bytes| String::from_utf8(bytes).unwrap())
    }

    fn reply(document_type: &str, records: &str) -> String {
        format!(r#"{{"document_type":"{document_type}","records":[{records}]}}"#)
    }

    #[test]
    fn compacts_envelope_without_normalizing_readings() {
        let input =
            r#" { "records": [{"birth_date":null,"name":"  Zoë?  "}], "document_type":"census" } "#;
        assert_eq!(
            check(input).unwrap(),
            "{\"document_type\":\"census\",\"records\":[{\"name\":\"  Zoë?  \",\"birth_date\":null}]}\n"
        );
        for (kind, record) in [
            (
                "registration",
                r#"{"name":null,"birth_date":"1870?","address":null,"occupation":null}"#,
            ),
            (
                "marriage",
                r#"{"spouse_1":null,"spouse_2":"A","marriage_date":null,"marriage_place":null}"#,
            ),
        ] {
            let input = reply(kind, record);
            assert_eq!(check(&input), Some(format!("{input}\n")));
        }
    }

    #[test]
    fn enforces_record_counts() {
        for kind in ["census", "registration", "marriage", "unknown"] {
            assert!(check(&reply(kind, "")).is_some());
        }
        for (kind, limit, record) in [
            ("census", 8, r#"{"name":"A","birth_date":null}"#),
            (
                "registration",
                1,
                r#"{"name":"A","birth_date":null,"address":null,"occupation":null}"#,
            ),
            (
                "marriage",
                1,
                r#"{"spouse_1":"A","spouse_2":null,"marriage_date":null,"marriage_place":null}"#,
            ),
            ("unknown", 0, r#"{"name":"A","birth_date":null}"#),
        ] {
            assert!(check(&reply(kind, &vec![record; limit].join(","))).is_some());
            assert!(check(&reply(kind, &vec![record; limit + 1].join(","))).is_none());
        }
    }

    #[test]
    fn rejects_invalid_envelopes() {
        for input in [
            r#"["census",[]]"#,
            r#"{"document_type":"census"}"#,
            r#"{"records":[]}"#,
            r#"{"document_type":"census","records":{}}"#,
            r#"{"document_type":"other","records":[]}"#,
            r#"{"document_type":{"unknown":null},"records":[]}"#,
            r#"{"document_type":"unknown","document_type":"unknown","records":[]}"#,
            r#"{"document_type":"unknown","records":[],"rec\u006frds":[]}"#,
            r#"{"document_type":"unknown","records":[],"extra":null}"#,
            r#"{"document_type":"unknown","records":[]} null"#,
            "",
        ] {
            assert!(check(input).is_none(), "accepted {input}");
        }
    }

    #[test]
    fn rejects_invalid_records() {
        for record in [
            r#"["A",null]"#,
            r#"{"name":"A"}"#,
            r#"{"name":"A","name":null,"birth_date":null}"#,
            r#"{"name":"A","birth_date":null,"extra":null}"#,
            r#"{"name":"A","birth_date":null,"address":null}"#,
            r#"{"name":null,"birth_date":null}"#,
            r#"{"name":"","birth_date":null}"#,
            r#"{"name":" \u2003 ","birth_date":null}"#,
            r#"{"name":"A\nB","birth_date":null}"#,
            r#"{"name":"A\u0085B","birth_date":null}"#,
            r#"{"name":"A\u202eB","birth_date":null}"#,
            r#"{"name":123,"birth_date":null}"#,
        ] {
            assert!(
                check(&reply("census", record)).is_none(),
                "accepted {record}"
            );
        }
        assert!(check(&reply(
            "registration",
            r#"{"name":"A","birth_date":null,"address":null}"#,
        ))
        .is_none());
        assert!(check(&reply(
            "marriage",
            r#"{"spouse_1":"A","spouse_2":null,"marriage_date":null}"#,
        ))
        .is_none());
    }

    #[test]
    fn bounds_utf8_and_input_size() {
        for (name, valid) in [
            ("é".repeat(128), true),
            (format!("{}A", "é".repeat(128)), false),
        ] {
            let record = format!(r#"{{"name":"{name}","birth_date":null}}"#);
            assert_eq!(check(&reply("census", &record)).is_some(), valid);
        }
        let invalid_utf8 =
            b"{\"document_type\":\"census\",\"records\":[{\"name\":\"\xff\",\"birth_date\":null}]}";
        assert!(validated_reply(invalid_utf8.as_slice()).is_none());
        let mut input = reply("unknown", "");
        input.extend(std::iter::repeat_n(' ', MAX_REPLY_BYTES - input.len()));
        assert!(check(&input).is_some());
        input.push(' ');
        assert!(check(&input).is_none());
    }

    #[test]
    fn rejects_deeply_nested_input() {
        let record = format!(
            r#"{{"name":{}null{},"birth_date":null}}"#,
            "[".repeat(4_000),
            "]".repeat(4_000),
        );
        assert!(check(&reply("census", &record)).is_none());
    }
}
