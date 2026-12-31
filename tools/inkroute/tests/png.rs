#![cfg(feature = "draft-png")]

use inkroute::png::{decode_color_png, decode_png};
use zlib_rs::{compress_bound, compress_slice, crc32::crc32, DeflateConfig, ReturnCode};

const SIGNATURE: &[u8; 8] = b"\x89PNG\r\n\x1a\n";
const PROFILE: [u8; 5] = [8, 0, 0, 0, 0];
const MAX_FILE_BYTES: usize = 8 * 1024 * 1024;
const MAX_IDATS: usize = 4096;

fn append_chunk(png: &mut Vec<u8>, kind: &[u8; 4], payload: &[u8]) {
    png.extend_from_slice(&u32::try_from(payload.len()).unwrap().to_be_bytes());
    png.extend_from_slice(kind);
    png.extend_from_slice(payload);
    png.extend_from_slice(&crc32(crc32(0, kind), payload).to_be_bytes());
}

fn chunk(kind: &[u8; 4], payload: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    append_chunk(&mut out, kind, payload);
    out
}

fn header(width: u32, height: u32, profile: [u8; 5]) -> Vec<u8> {
    let mut payload = [0; 13];
    payload[..4].copy_from_slice(&width.to_be_bytes());
    payload[4..8].copy_from_slice(&height.to_be_bytes());
    payload[8..].copy_from_slice(&profile);
    chunk(b"IHDR", &payload)
}

fn png(chunks: &[Vec<u8>]) -> Vec<u8> {
    let mut out = SIGNATURE.to_vec();
    for chunk in chunks {
        out.extend_from_slice(chunk);
    }
    append_chunk(&mut out, b"IEND", &[]);
    out
}

fn compress(raw: &[u8], config: DeflateConfig) -> Vec<u8> {
    let mut out = vec![0; compress_bound(raw.len()) + 16];
    let (compressed, status) = compress_slice(&mut out, raw, config);
    assert_eq!(status, ReturnCode::Ok);
    let size = compressed.len();
    out.truncate(size);
    out
}

fn zlib(raw: &[u8]) -> Vec<u8> {
    compress(raw, DeflateConfig::default())
}

fn image(width: u32, height: u32, profile: [u8; 5], raw: &[u8]) -> Vec<u8> {
    png(&[header(width, height, profile), chunk(b"IDAT", &zlib(raw))])
}

fn assert_page(data: &[u8], width: u32, height: u32, pixels: &[u8]) {
    let Ok(page) = decode_png(data) else {
        panic!("rejected valid {width}x{height} PNG ({} bytes)", data.len());
    };
    assert_eq!((page.width, page.height), (width, height));
    assert_eq!(page.pixels.len(), pixels.len());
    assert!(page.pixels == pixels, "unexpected grayscale pixels");
}

fn reject(label: &str, data: &[u8]) {
    assert!(decode_png(data).is_err(), "accepted {label}");
    assert!(
        decode_color_png(data).is_err(),
        "color decoder accepted {label}"
    );
}

#[test]
fn grayscale_filters_across_split_idats() {
    let raw = [
        0, 10, 20, 30, // None
        1, 250, 10, 16, // Sub, including wraparound
        2, 11, 5, 1, // Up
        3, 18, 26, 30, // Average
        4, 1, 4, 6, // Paeth
    ];
    let compressed = zlib(&raw);
    let mut chunks = vec![header(3, 5, PROFILE)];
    chunks.push(chunk(b"IDAT", &[]));
    for byte in compressed.chunks(1) {
        chunks.push(chunk(b"IDAT", byte));
        chunks.push(chunk(b"IDAT", &[]));
    }
    let data = png(&chunks);
    let expected = [10, 20, 30, 250, 4, 20, 5, 9, 21, 20, 40, 60, 21, 44, 66];
    assert_page(&data, 3, 5, &expected);
    let (page, rgb) = decode_color_png(&data).unwrap();
    assert_eq!(page, decode_png(&data).unwrap());
    let expected_rgb: Vec<_> = expected.into_iter().flat_map(|g| [g; 3]).collect();
    assert_eq!(rgb, expected_rgb);
}

#[test]
fn rgb_unfilters_before_retention_and_grayscale_conversion() {
    let profile = [8, 2, 0, 0, 0];
    let raw = [
        0, 255, 0, 0, 0, 255, 0, 0, 0, 255, // None
        1, 255, 0, 0, 1, 255, 0, 0, 1, 255, // Sub
        2, 0, 0, 0, 0, 0, 0, 0, 0, 0, // Up
        3, 128, 0, 0, 129, 128, 0, 0, 129, 128, // Average
        4, 0, 0, 255, 0, 0, 1, 0, 0, 0, // Paeth: add blue to the first pixel
    ];
    let data = image(3, 5, profile, &raw);
    let mut expected_gray = [76, 150, 29].repeat(4);
    expected_gray.extend_from_slice(&[105, 150, 29]);
    assert_page(&data, 3, 5, &expected_gray);
    let (page, rgb) = decode_color_png(&data).unwrap();
    assert_eq!(page, decode_png(&data).unwrap());
    let mut expected_rgb = [255, 0, 0, 0, 255, 0, 0, 0, 255].repeat(4);
    expected_rgb.extend_from_slice(&[255, 0, 255, 0, 255, 0, 0, 0, 255]);
    assert_eq!(rgb, expected_rgb);
}

#[test]
fn image_data_crosses_inflate_blocks() {
    let (width, height) = (512, 257);
    let row: Vec<_> = (0..=255).cycle().take(width as usize).collect();
    let mut scanline = vec![0];
    scanline.extend_from_slice(&row);
    let mut raw = scanline.repeat(height as usize);
    let expected = row.repeat(height as usize);
    for level in [0, 9] {
        let compressed = compress(&raw, DeflateConfig::new(level));
        let data = png(&[header(width, height, PROFILE), chunk(b"IDAT", &compressed)]);
        assert_page(&data, width, height, &expected);
    }
    raw[256 * scanline.len()] = 5;
    reject(
        "invalid filter late in the image",
        &image(width, height, PROFILE, &raw),
    );
}

#[test]
fn requires_signature_chunk_crcs_and_exact_eof() {
    let data = image(1, 1, PROFILE, b"\0\xff");
    for (label, index) in [
        ("bad signature", 0),
        ("bad IHDR CRC", 32),
        ("bad IDAT CRC", data.len() - 13),
        ("bad IEND CRC", data.len() - 1),
    ] {
        let mut bad = data.clone();
        bad[index] ^= 1;
        reject(label, &bad);
    }
    for end in 0..data.len() {
        reject(&format!("{end}-byte prefix"), &data[..end]);
    }
    let mut bad_length = data.clone();
    bad_length[33..37].copy_from_slice(&u32::MAX.to_be_bytes());
    reject("oversized declared chunk length", &bad_length);
    reject("prefixed PNG", &[b"GIF89a".as_slice(), &data].concat());
    reject("trailing byte", &[data.as_slice(), b"\0"].concat());
    reject("concatenated PNG files", &[data.as_slice(), &data].concat());
}

#[test]
fn only_minimal_chunks_in_order() {
    let ihdr = header(1, 1, PROFILE);
    let compressed = zlib(b"\0\xff");
    let idat = chunk(b"IDAT", &compressed);
    for (label, extra) in [
        ("text", chunk(b"tEXt", b"Note\0Synthetic")),
        ("transparency", chunk(b"tRNS", b"\0\xff")),
        ("palette", chunk(b"PLTE", b"\0\0\0")),
        ("duplicate IHDR", ihdr.clone()),
        ("unknown critical chunk", chunk(b"ABCD", &[])),
    ] {
        reject(label, &png(&[ihdr.clone(), extra, idat.clone()]));
    }
    reject("no IHDR", &png(std::slice::from_ref(&idat)));
    reject("no IDAT", &png(std::slice::from_ref(&ihdr)));
    reject("IDAT before IHDR", &png(&[idat.clone(), ihdr.clone()]));
    for payload in [&ihdr[8..20], &[&ihdr[8..21], b"\0"].concat()] {
        reject(
            "wrong IHDR length",
            &png(&[chunk(b"IHDR", payload), idat.clone()]),
        );
    }
    let mut nonempty_end = SIGNATURE.to_vec();
    nonempty_end.extend_from_slice(&ihdr);
    nonempty_end.extend_from_slice(&idat);
    append_chunk(&mut nonempty_end, b"IEND", b"\0");
    reject("nonempty IEND", &nonempty_end);
    reject(
        "interrupted IDAT sequence",
        &png(&[
            ihdr,
            chunk(b"IDAT", &compressed[..1]),
            chunk(b"tEXt", b"Note\0Synthetic"),
            chunk(b"IDAT", &compressed[1..]),
        ]),
    );
}

#[test]
fn counts_empty_idats_toward_the_chunk_cap() {
    let mut chunks = vec![header(1, 1, PROFILE)];
    chunks.extend((0..MAX_IDATS - 1).map(|_| chunk(b"IDAT", &[])));
    chunks.push(chunk(b"IDAT", &zlib(b"\0\xff")));
    assert_page(&png(&chunks), 1, 1, &[255]);
    chunks.push(chunk(b"IDAT", &[]));
    reject("4097 IDATs", &png(&chunks));
}

#[test]
fn only_admits_supported_header_profiles() {
    for (label, profile, raw) in [
        (
            "16-bit grayscale",
            [16, 0, 0, 0, 0],
            b"\0\xff\xff".as_slice(),
        ),
        ("indexed color", [8, 3, 0, 0, 0], b"\0\0"),
        ("grayscale with alpha", [8, 4, 0, 0, 0], b"\0\xff\xff"),
        ("RGB with alpha", [8, 6, 0, 0, 0], b"\0\xff\xff\xff\xff"),
        ("compression method", [8, 0, 1, 0, 0], b"\0\xff"),
        ("filter method", [8, 0, 0, 1, 0], b"\0\xff"),
        ("Adam7 interlace", [8, 0, 0, 0, 1], b"\0\xff"),
    ] {
        reject(label, &image(1, 1, profile, raw));
    }
}

#[test]
fn enforces_dimension_and_pixel_caps() {
    for (width, height) in [(10_000, 1), (1, 10_000), (2048, 2048)] {
        let raw = vec![0; (width as usize + 1) * height as usize];
        let expected = vec![0; width as usize * height as usize];
        assert_page(
            &image(width, height, PROFILE, &raw),
            width,
            height,
            &expected,
        );
    }
    for (width, height) in [(0, 1), (1, 0), (10_001, 1), (1, 10_001), (2048, 2049)] {
        let raw = vec![0; (width as usize + 1) * height as usize];
        reject(
            &format!("dimensions {width}x{height}"),
            &image(width, height, PROFILE, &raw),
        );
    }
}

#[test]
fn enforces_file_size_cap_without_relying_on_trailing_junk() {
    let (width, height) = (2048, 1364);
    let raw = vec![0; (3 * width as usize + 1) * height as usize];
    let compressed = compress(&raw, DeflateConfig::new(0));
    let ihdr = header(width, height, [8, 2, 0, 0, 0]);
    let sized_png = |size: usize| {
        // Tune the length with 5-byte empty stored blocks and 12-byte empty IDATs.
        let padding = size - (SIGNATURE.len() + ihdr.len() + compressed.len() + 24);
        let blocks = (0_usize..12)
            .find(|n| (padding - 5 * n).is_multiple_of(12))
            .unwrap();
        let mut stream = compressed[..2].to_vec();
        stream.extend_from_slice(&[0, 0, 0, 255, 255].repeat(blocks));
        stream.extend_from_slice(&compressed[2..]);
        let empty_idats = (padding - 5 * blocks) / 12;
        assert!(empty_idats < MAX_IDATS);
        let mut out = Vec::with_capacity(size);
        out.extend_from_slice(SIGNATURE);
        out.extend_from_slice(&ihdr);
        append_chunk(&mut out, b"IDAT", &stream);
        for _ in 0..empty_idats {
            append_chunk(&mut out, b"IDAT", &[]);
        }
        append_chunk(&mut out, b"IEND", &[]);
        assert_eq!(out.len(), size);
        out
    };
    let expected = vec![0; width as usize * height as usize];
    assert_page(&sized_png(MAX_FILE_BYTES), width, height, &expected);
    reject("file one byte over the cap", &sized_png(MAX_FILE_BYTES + 1));
}

#[test]
fn requires_one_complete_zlib_stream_with_exact_scanlines() {
    let raw = b"\0\xff";
    let compressed = zlib(raw);
    let mut bad_adler = compressed.clone();
    *bad_adler.last_mut().unwrap() ^= 1;
    let mut bad_header = compressed.clone();
    bad_header[1] ^= 1;
    let other_wrapper = |window_bits| {
        compress(
            raw,
            DeflateConfig {
                window_bits,
                ..DeflateConfig::default()
            },
        )
    };
    for (label, payload) in [
        ("empty IDAT", vec![]),
        ("invalid zlib", b"invalid".to_vec()),
        ("raw deflate", other_wrapper(-15)),
        ("gzip", other_wrapper(31)),
        ("bad zlib header check", bad_header),
        ("bad Adler-32", bad_adler),
        (
            "truncated zlib",
            compressed[..compressed.len() - 1].to_vec(),
        ),
        ("short output", zlib(b"\0")),
        ("one extra output byte", zlib(b"\0\xff\0")),
        ("excess output", zlib(&vec![0; 128 * 1024])),
        ("invalid filter", zlib(b"\x05\xff")),
        (
            "trailing compressed byte",
            [compressed.as_slice(), b"\0"].concat(),
        ),
        (
            "concatenated zlib streams",
            [compressed.as_slice(), &zlib(b"")].concat(),
        ),
    ] {
        reject(
            label,
            &png(&[header(1, 1, PROFILE), chunk(b"IDAT", &payload)]),
        );
    }
    reject(
        "nonempty IDAT after stream end",
        &png(&[
            header(1, 1, PROFILE),
            chunk(b"IDAT", &compressed),
            chunk(b"IDAT", b"\0"),
        ]),
    );
}
