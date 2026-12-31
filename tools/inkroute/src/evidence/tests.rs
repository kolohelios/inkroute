use super::*;

fn reply(text: &str, rows: &[[(char, f32); 3]]) -> Vec<u8> {
    let mut bytes = b"CTC1".to_vec();
    bytes.extend((text.len() as u16).to_be_bytes());
    bytes.extend(text.as_bytes());
    bytes.extend((rows.len() as u16).to_be_bytes());
    bytes.push(if rows.is_empty() { 0 } else { 3 });
    for &(label, score) in rows.iter().flatten() {
        bytes.extend((label as u32).to_be_bytes());
        bytes.extend(score.to_be_bytes());
    }
    bytes
}

const A: [(char, f32); 3] = [('\0', 0.25), ('é', 0.5), ('a', 0.25)];
const BLANK: [(char, f32); 3] = [('\0', 0.5), ('é', 0.5), ('a', 0.0)];

#[test]
fn peaks_align_to_collapsed_steps_not_utf8_bytes() {
    let strong = [('\0', 0.0), ('é', 0.875), ('a', 0.125)];
    let raw = reply("éé", &[A, strong, A, BLANK, A]);
    let (text, data) = decode(&raw, || Ok(())).unwrap();
    assert_eq!(text, "éé");
    let data = data.unwrap();
    assert_eq!(data.characters.len(), 2);
    let first = &data.characters[0];
    assert_eq!((first.start, first.end, first.peak_step), (0, 3, 1));
    assert_eq!((first.emission, first.blank), (0.875, 0.0));
    assert_eq!(first.competitors[0].symbol, 'a');
    assert_eq!(first.competitors[0].emission, 0.125);
    assert_eq!(data.characters[1].start, 4);
    assert_eq!(data.words[0].byte_end, 4);
    assert_eq!(data.lines.len(), 5);
    assert!((data.retained_mass - 1.0).abs() < 1e-10);
    assert_ne!(data.lines[0].text, text);
}

#[test]
fn roundoff_cannot_inflate_line_mass_or_hide_pruning() {
    let mut row = [('Σ', 0.0); 3];
    row[0] = ('\0', 5e-5);
    row[1] = ('a', 1.0);
    assert!(parse(&reply("a", &[row])).is_none());
    row[0].1 = 1e-7;
    let (_, data) = decode(&reply("a", &[row; 4]), || Ok(())).unwrap();
    let data = data.unwrap();
    assert!((data.retained_mass - 1.0).abs() < 1e-12);
    assert_eq!(data.characters[0].emission, 1.0);

    let mut bytes = reply("a", &[]);
    bytes.truncate(bytes.len() - 3);
    bytes.extend([0, 1, 17]);
    for (i, ch) in "\0abcdefghijklmnop".chars().enumerate() {
        bytes.extend((ch as u32).to_be_bytes());
        let emission: f32 = if i == 1 { 0.5 } else { 0.015625 };
        bytes.extend(emission.to_be_bytes());
    }
    let (_, data) = decode(&bytes, || Ok(())).unwrap();
    assert_eq!(data.unwrap().retained_mass, 0.75);
}

#[test]
fn absent_emissions_keep_the_exact_reading() {
    for text in ["", "  Σ\n", "中"] {
        let (greedy, data) = decode(&reply(text, &[]), || Ok(())).unwrap();
        assert_eq!(greedy, text);
        assert!(data.is_none());
    }
}

#[test]
fn rejects_invalid_or_misaligned_evidence() {
    let bad = |raw: &[u8]| {
        assert_eq!(decode(raw, || Ok(())).unwrap_err(), Failure::Malformed);
    };
    let mut raw = reply("é", &[A]);
    for n in 0..raw.len() {
        bad(&raw[..n]);
    }
    raw.push(0);
    bad(&raw);
    for text in ["a", "éé", ""] {
        bad(&reply(text, &[A]));
    }
    bad(&reply("é", &[A; 385]));
    for (offset, value) in [(0, 1), (6, 255), (10, 1), (10, 18)] {
        let mut bytes = reply("é", &[A]);
        bytes[offset] = value;
        bad(&bytes);
    }
    for score in [f32::NAN, f32::INFINITY, -0.1, 1.1, 0.1, 0.3] {
        let mut row = A;
        row[0].1 = score;
        bad(&reply("é", &[row]));
    }
    for (i, ch) in [(0, 'b'), (1, '\0'), (2, 'é')] {
        let mut row = A;
        row[i].0 = ch;
        bad(&reply("é", &[row]));
    }
    let mut unsorted = A;
    unsorted.swap(1, 2);
    bad(&reply("é", &[unsorted]));
    let mut bytes = reply("é", &[A]);
    bytes[19..23].copy_from_slice(&0xd800u32.to_be_bytes());
    bad(&bytes);
    assert_eq!(
        decode(&raw, || Err(Failure::Cancelled)).unwrap_err(),
        Failure::Cancelled
    );
}
