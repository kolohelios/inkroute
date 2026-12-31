//! Admit only fixed synthetic crops, never arbitrary handwriting.
use inkroute::authorization::{EvidenceGrant, RevCity};
use inkroute::Crop;
use sha2::{Digest, Sha256};
use std::io::{self, Read, Write};
use std::process::ExitCode;

const SHA256: &str = "2d59a70c574ac3c5ab1d6dd3fd20ebe613f8aebd407f6a62a1d6ccca25a1deed";

// Independent admission AFTER routing. These hashes never enter detection.
const MIXED: &[(u32, u32, &str)] = &[
    (
        189,
        110,
        "bcef13f0dbfac5ee2346d9c830f6572f7292e409e1dcd9efa542f37fe0642076",
    ),
    (
        202,
        110,
        "c4d3b377666ea8029bd4b63081d7ec53324c01def7986f3d9afb15abc0d895f8",
    ),
    (
        216,
        110,
        "9496f7e47a2c5dbda3a40777c4058aa160305bfa0613c817dcd252f492e0cdc2",
    ),
    (
        690,
        116,
        "10d629bf93828a4f1625ea08989481579060ded06a74e5051528b128c495e07a",
    ),
    (
        713,
        106,
        "37aa51090b48c6a859005ecd312954fa7fbb205e68d0a5076e4ffd9dd2d5795d",
    ),
    (
        415,
        108,
        "acb9ec436a65053a09813defe1ed8a4cdacba6dd043642bdf63f2a449f921b44",
    ),
];

fn run() -> Option<()> {
    let mut args = std::env::args_os().skip(1);
    let runtime = RevCity {
        worker: args.next()?.into(),
        pin: args.next()?.into_string().ok()?,
        python: args.next()?.into(),
        verifier: args.next()?.into(),
    };
    let allowed = match args.next() {
        None => &[(384, 88, SHA256)][..],
        Some(flag) if flag == "--mixed" && args.next().is_none() => MIXED,
        _ => return None,
    };
    let mut pixels = Vec::new();
    io::stdin()
        .take(u64::from(allowed.iter().map(|(w, h, _)| w * h).max()?) + 1)
        .read_to_end(&mut pixels)
        .ok()?;
    let digest = format!("{:x}", Sha256::digest(&pixels));
    let &(width, height, _) = allowed.iter().find(|(_, _, hash)| *hash == digest)?;
    let grant = EvidenceGrant::new(Crop::new(width, height, &pixels).ok()?, runtime).ok()?;
    let evidence = grant.execute_local().ok()?;
    // This fixed smoke probe must exercise actual aligned emissions, not
    // merely return the greedy-only fallback for an unsupported codec.
    if allowed.len() == 1 {
        evidence.alternatives.as_ref()?;
    }
    let mut bytes = serde_json::to_vec_pretty(&evidence).ok()?;
    bytes.push(b'\n');
    io::stdout().lock().write_all(&bytes).ok()
}

fn main() -> ExitCode {
    if run().is_some() {
        ExitCode::SUCCESS
    } else {
        eprintln!("RevCity evidence: synthetic comparison failed");
        ExitCode::FAILURE
    }
}
