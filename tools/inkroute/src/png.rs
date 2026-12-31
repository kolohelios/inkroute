//! Decoder for the minimal PNG profile used for synthetic draft pages.

mod scanlines;

use zlib_rs::{crc32::crc32, Inflate, InflateFlush, Status};

const SIGNATURE: &[u8] = b"\x89PNG\r\n\x1a\n";
const MAX_BYTES: usize = 8 * 1024 * 1024;
const MAX_DIMENSION: u32 = 10_000;
const MAX_IDAT_CHUNKS: usize = 4096;

/// A page of tightly packed, row-major 8-bit grayscale pixels.
#[derive(Debug, PartialEq, Eq)]
pub struct Page {
    pub width: u32,
    pub height: u32,
    pub pixels: Vec<u8>,
}

#[derive(Debug, Eq, PartialEq)]
pub struct InvalidPng;

/// Decode a non-interlaced, 8-bit grayscale or RGB draft PNG.
pub fn decode_png(data: &[u8]) -> Result<Page, InvalidPng> {
    decode(data, None)
}

/// Decode the same PNG profile as [`decode_png`], retaining tightly packed,
/// row-major RGB bytes alongside the grayscale page. Grayscale samples are
/// repeated in all three RGB channels.
pub fn decode_color_png(data: &[u8]) -> Result<(Page, Vec<u8>), InvalidPng> {
    let mut rgb = Vec::new();
    let page = decode(data, Some(&mut rgb))?;
    Ok((page, rgb))
}

fn decode(data: &[u8], rgb: Option<&mut Vec<u8>>) -> Result<Page, InvalidPng> {
    if data.len() > MAX_BYTES {
        return Err(InvalidPng);
    }
    let mut chunks = data.strip_prefix(SIGNATURE).ok_or(InvalidPng)?;
    let header = read_chunk(&mut chunks)?;
    if header.kind != b"IHDR" {
        return Err(InvalidPng);
    }
    let (width, rest) = header.payload.split_first_chunk::<4>().ok_or(InvalidPng)?;
    let (height, profile) = rest.split_first_chunk::<4>().ok_or(InvalidPng)?;
    let width = u32::from_be_bytes(*width);
    let height = u32::from_be_bytes(*height);
    let channels = match profile {
        [8, 0, 0, 0, 0] => 1,
        [8, 2, 0, 0, 0] => 3,
        _ => return Err(InvalidPng),
    };
    if !(1..=MAX_DIMENSION).contains(&width) || !(1..=MAX_DIMENSION).contains(&height) {
        return Err(InvalidPng);
    }
    let (columns, rows) = (width as usize, height as usize);
    if columns * rows > crate::MAX_PIXELS {
        return Err(InvalidPng);
    }

    let mut compressed = Vec::new();
    let mut idat_count = 0;
    loop {
        let chunk = read_chunk(&mut chunks)?;
        match chunk.kind {
            b"IDAT" if idat_count < MAX_IDAT_CHUNKS => {
                idat_count += 1;
                compressed.extend_from_slice(chunk.payload);
            }
            b"IEND" if idat_count != 0 && chunk.payload.is_empty() && chunks.is_empty() => {
                break;
            }
            _ => return Err(InvalidPng),
        }
    }

    let expected = (1 + columns * channels) * rows;
    // A spare byte lets inflate finish the trailer while still detecting excess output.
    let mut filtered = vec![0; expected + 1];
    let mut inflater = Inflate::new(true, 15);
    if inflater
        .decompress(&compressed, &mut filtered, InflateFlush::Finish)
        .map_err(|_| InvalidPng)?
        != Status::StreamEnd
        || inflater.total_in() != compressed.len() as u64
        || inflater.total_out() != expected as u64
    {
        return Err(InvalidPng);
    }
    filtered.truncate(expected);
    let pixels = scanlines::decode(&mut filtered, columns, channels, rgb)?;
    Ok(Page {
        width,
        height,
        pixels,
    })
}

struct Chunk<'a> {
    kind: &'a [u8; 4],
    payload: &'a [u8],
}

fn read_chunk<'a>(input: &mut &'a [u8]) -> Result<Chunk<'a>, InvalidPng> {
    let (size, tail) = input.split_first_chunk::<4>().ok_or(InvalidPng)?;
    let size = usize::try_from(u32::from_be_bytes(*size)).map_err(|_| InvalidPng)?;
    let body_len = size.checked_add(4).ok_or(InvalidPng)?;
    let (body, tail) = tail.split_at_checked(body_len).ok_or(InvalidPng)?;
    let (crc, tail) = tail.split_first_chunk::<4>().ok_or(InvalidPng)?;
    if crc32(0, body) != u32::from_be_bytes(*crc) {
        return Err(InvalidPng);
    }
    let (kind, payload) = body.split_first_chunk::<4>().ok_or(InvalidPng)?;
    *input = tail;
    Ok(Chunk { kind, payload })
}
