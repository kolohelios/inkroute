//! Experimental geometry only. No recognition workers or template inputs.
#![forbid(unsafe_code)]
use inkroute::{dense_grid::detect, png::decode_png};
use std::io::{self, Read};
use std::process::ExitCode;

fn run() -> Option<()> {
    let mut bytes = Vec::new();
    io::stdin()
        .take(8 * 1024 * 1024 + 1)
        .read_to_end(&mut bytes)
        .ok()?;
    let page = decode_png(&bytes).ok()?;
    println!("{}", serde_json::to_string(&detect(&page)).ok()?);
    Some(())
}

fn main() -> ExitCode {
    if std::env::args_os().len() == 1 && run().is_some() {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(2)
    }
}
