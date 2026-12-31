//! Only the fixed synthetic E16 line is admitted, never an arbitrary crop.
use inkroute::authorization::{EvidenceGrant, RevCity};
use inkroute::Crop;
use sha2::{Digest, Sha256};
use std::io::{self, Read, Write};
use std::process::ExitCode;

const SHA256: &str = "2d59a70c574ac3c5ab1d6dd3fd20ebe613f8aebd407f6a62a1d6ccca25a1deed";

fn run() -> Option<()> {
    let mut args = std::env::args_os().skip(1);
    let runtime = RevCity {
        worker: args.next()?.into(),
        pin: args.next()?.into_string().ok()?,
        python: args.next()?.into(),
        verifier: args.next()?.into(),
    };
    if args.next().is_some() {
        return None;
    }
    let mut pixels = Vec::new();
    io::stdin()
        .take(384 * 88 + 1)
        .read_to_end(&mut pixels)
        .ok()?;
    if format!("{:x}", Sha256::digest(&pixels)) != SHA256 {
        return None;
    }
    let grant = EvidenceGrant::new(Crop::new(384, 88, &pixels).ok()?, runtime).ok()?;
    let evidence = grant.execute_local().ok()?;
    // This fixed smoke probe must exercise actual aligned emissions, not
    // merely return the greedy-only fallback for an unsupported codec.
    evidence.alternatives.as_ref()?;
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
