//! Bounded, uncalibrated RevCity alternatives for an explicitly authorized line.
//! See [`crate::authorization::EvidenceGrant`]. This is not the draft wire format.
mod beam;
mod words;
pub use words::{Candidate, Word};

use crate::Failure;
use serde::Serialize;

const WIDTH: usize = 512;
const MAX_STEPS: usize = 384;
const DISPLAY: usize = 5;
type Frame = Vec<(char, f64)>;

/// The worker's exact greedy text is never replaced by a different path.
#[derive(Debug, Serialize)]
pub struct Evidence {
    pub version: u8,
    pub review_required: bool,
    pub calibrated: bool,
    pub engine: &'static str,
    pub runtime_sha256: String,
    pub crop_sha256: String,
    pub width: u32,
    pub height: u32,
    pub text: String,
    /// None for no reading or a worker that could not expose compatible emissions.
    pub alternatives: Option<Alternatives>,
}

#[derive(Debug, Serialize)]
pub struct Alternatives {
    pub decoder: &'static str,
    pub beam_width: usize,
    pub nonblank_limit: usize,
    pub steps: usize,
    pub retained_paths: usize,
    pub retained_mass: f64,
    pub incompatible_word_count_mass: f64,
    pub characters: Vec<Character>,
    pub words: Vec<Word>,
    /// Top complete readings. Never reconstruct one by joining marginal winners.
    pub lines: Vec<Candidate>,
}

/// Zero-based half-open model steps, not image coordinates. Competitors and
/// blank are sampled at the greedy symbol's peak, not across the entire run.
#[derive(Debug, Serialize)]
pub struct Character {
    pub symbol: char,
    pub start: usize,
    pub end: usize,
    pub peak_step: usize,
    pub emission: f64,
    pub blank: f64,
    pub competitors: Vec<Emission>,
}

#[derive(Debug, Serialize)]
pub struct Emission {
    pub symbol: char,
    pub emission: f64,
}

fn parse(bytes: &[u8]) -> Option<(&str, Vec<Frame>)> {
    let (length, rest) = bytes.strip_prefix(b"CTC1")?.split_first_chunk()?;
    let (text, rest) = rest.split_at_checked(u16::from_be_bytes(*length) as usize)?;
    let text = std::str::from_utf8(text).ok()?;
    let ([a, b, n], data) = rest.split_first_chunk()?;
    let steps = u16::from_be_bytes([*a, *b]) as usize;
    let count = *n as usize;
    if steps == 0 && count == 0 && data.is_empty() {
        return Some((text, vec![]));
    }
    if text.is_empty()
        || !(1..=MAX_STEPS).contains(&steps)
        || !(2..=17).contains(&count)
        || data.len() != steps * count * 8
    {
        return None;
    }
    let mut frames = Vec::with_capacity(steps);
    for bytes in data.chunks_exact(count * 8) {
        let mut frame: Frame = Vec::with_capacity(count);
        let mut sum = 0.0;
        for (index, chunk) in bytes.chunks_exact(8).enumerate() {
            let (code, score) = chunk.split_first_chunk()?;
            let symbol = char::from_u32(u32::from_be_bytes(*code))?;
            let score = f64::from(f32::from_be_bytes(score.try_into().ok()?));
            if (symbol == '\0') != (index == 0)
                || !(0.0..=1.0).contains(&score)
                || frame.iter().any(|&(c, _)| c == symbol)
                || (index > 1 && score > frame[index - 1].1)
            {
                return None;
            }
            sum += score;
            frame.push((symbol, score));
        }
        // Top-k truncation loses mass, but cannot create it.
        const TOLERANCE: f64 = 2e-6;
        if sum <= 0.0 || sum > 1.0 + TOLERANCE || (count < 17 && sum < 1.0 - TOLERANCE) {
            return None;
        }
        frames.push(frame);
    }
    Some((text, frames))
}

fn characters(frames: &[Frame]) -> Vec<Character> {
    let mut result: Vec<Character> = Vec::new();
    for (step, row) in frames.iter().enumerate() {
        let (symbol, emission) = row[1];
        if row[0].1 >= emission {
            continue;
        }
        let start = match result.last_mut() {
            Some(last) if last.end == step && last.symbol == symbol => {
                last.end += 1;
                if last.emission >= emission {
                    continue;
                }
                let start = last.start;
                result.pop();
                start
            }
            _ => step,
        };
        result.push(Character {
            symbol,
            start,
            end: step + 1,
            peak_step: step,
            emission,
            blank: row[0].1,
            competitors: row[2..]
                .iter()
                .take(DISPLAY)
                .map(|&(symbol, emission)| Emission { symbol, emission })
                .collect(),
        });
    }
    result
}

pub(crate) fn decode(
    bytes: &[u8],
    check: impl Fn() -> Result<(), Failure>,
) -> Result<(String, Option<Alternatives>), Failure> {
    check()?;
    let (text, mut frames) = parse(bytes).ok_or(Failure::Malformed)?;
    if frames.is_empty() {
        return Ok((text.to_owned(), None));
    }
    let characters = characters(&frames);
    if !text.chars().eq(characters.iter().map(|c| c.symbol)) {
        return Err(Failure::Malformed);
    }
    // Keep reported peaks verbatim. Only remove float32 rounding excess for
    // search; never scale up a row that lost mass through label pruning.
    for row in &mut frames {
        let sum: f64 = row.iter().map(|pair| pair.1).sum();
        if sum > 1.0 {
            for (_, score) in row {
                *score /= sum;
            }
        }
    }
    let paths = beam::search(&frames, WIDTH, &check)?;
    if paths.is_empty() {
        // Extreme diffuse emissions can underflow. Do not fabricate scores.
        return Ok((text.to_owned(), None));
    }
    let (words, incompatible_word_count_mass) = words::summarize(text, &paths);
    let retained_mass = paths.iter().map(|p| p.1).sum();
    let retained_paths = paths.len();
    let lines = paths
        .into_iter()
        .take(DISPLAY)
        .map(|(text, mass)| Candidate { text, mass })
        .collect();
    check()?;
    Ok((
        text.to_owned(),
        Some(Alternatives {
            decoder: "ctc-prefix-v1",
            beam_width: WIDTH,
            nonblank_limit: frames[0].len() - 1,
            steps: frames.len(),
            retained_paths,
            retained_mass,
            incompatible_word_count_mass,
            characters,
            words,
            lines,
        }),
    ))
}

#[cfg(test)]
mod tests;
