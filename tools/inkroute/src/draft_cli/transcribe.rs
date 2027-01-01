//! Naming a file here authorizes one whole-page local pass and private output.
use super::{bundle, monitor, review, Error};
use inkroute::{
    authorization::{transcribe::LocalGrant, RevCity},
    execution::Abort,
};
use rustix::{
    fs::{open, Mode, OFlags},
    process::getppid,
};
use std::{
    env,
    ffi::OsString,
    fs::File,
    io::Read,
    path::{Path, PathBuf},
    process::ExitCode,
};

const USAGE:&str="inkroute transcribe document.png\nAuthorize one local read of the entire PNG and creation of document.inkroute/ beside it. The review includes the source image. No network or automatic acceptance. Configure an absolute INKROUTE_VISION worker path first. INKROUTE_TROCR or INKROUTE_APS and their respective _PIN settings authorize offline handwriting comparisons.";

fn launch(path: &Path) -> Result<(), Error> {
    let watch = monitor(getppid())?;
    let dest = path.with_extension("inkroute");
    if dest.symlink_metadata().is_ok() {
        return Err(Error::Exists);
    }
    let root = Path::new(option_env!("INKROUTE_DRAFT_ROOT").ok_or(Error::Failed)?);
    let vision = env::var_os("INKROUTE_VISION")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute() && p.is_file())
        .ok_or(Error::Configuration)?;
    let revcity = match (
        env::var_os("INKROUTE_REVCITY"),
        env::var_os("INKROUTE_REVCITY_PIN"),
    ) {
        (None, None) => None,
        (Some(worker), Some(pin)) => Some(RevCity {
            worker: worker.into(),
            pin: pin.into_string().map_err(|_| Error::Configuration)?,
            python: option_env!("INKROUTE_DRAFT_PYTHON")
                .ok_or(Error::Failed)?
                .into(),
            verifier: root.join("lib/inkroute/adapters/revcity/runtime_pin.py"),
        }),
        _ => return Err(Error::Configuration),
    };
    let input = File::from(
        open(
            path,
            OFlags::RDONLY | OFlags::CLOEXEC | OFlags::NONBLOCK | OFlags::NOFOLLOW,
            Mode::empty(),
        )
        .map_err(|_| Error::InvalidImage)?,
    );
    if !input.metadata().is_ok_and(|m| m.is_file()) {
        return Err(Error::InvalidImage);
    }
    let mut png = Vec::new();
    input
        .take(8 * 1024 * 1024 + 1)
        .read_to_end(&mut png)
        .map_err(|_| Error::InvalidImage)?;
    let grant = LocalGrant::new(
        &png,
        root.join("libexec/inkroute-recognize"),
        vision,
        revcity,
    );
    let grant = match (
        env::var_os("INKROUTE_TROCR"),
        env::var_os("INKROUTE_TROCR_PIN"),
    ) {
        (None, None) => grant,
        (Some(runtime), Some(pin)) => grant
            .with_trocr(
                runtime.into(),
                pin.into_string().map_err(|_| Error::Configuration)?,
                option_env!("INKROUTE_DRAFT_PYTHON")
                    .ok_or(Error::Failed)?
                    .into(),
                root.join("libexec/trocr/worker.py"),
            )
            .map_err(|_| Error::Configuration)?,
        _ => return Err(Error::Configuration),
    };
    let grant = match (env::var_os("INKROUTE_APS"), env::var_os("INKROUTE_APS_PIN")) {
        (None, None) => grant,
        (Some(runtime), Some(pin)) => grant
            .with_aps(
                runtime.into(),
                pin.into_string().map_err(|_| Error::Configuration)?,
                option_env!("INKROUTE_DRAFT_PYTHON")
                    .ok_or(Error::Failed)?
                    .into(),
                root.join("libexec/trocr/aps.py"),
            )
            .map_err(|_| Error::Configuration)?,
        _ => return Err(Error::Configuration),
    };
    let (text, report) = watch.supervise(grant.revoker(), || {
        grant.execute().map_err(|e| match e {
            Abort::InvalidCrop => Error::InvalidImage,
            _ => Error::Failed,
        })
    })?;
    let json = serde_json::to_vec(&report).map_err(|_| Error::Failed)?;
    if json.len() > 16 * 1024 * 1024 {
        return Err(Error::Failed);
    }
    watch.check()?;
    let html = review::render(&png, &report, &text);
    bundle::publish(&dest, text.as_bytes(), &json, html.as_bytes(), || {
        watch.check()
    })
}

pub(crate) fn run(mut args: impl Iterator<Item = OsString>) -> ExitCode {
    let result = match (args.next(), args.next()) {
        (Some(arg), None) if arg == "--help" => {
            println!("{USAGE}");
            return ExitCode::SUCCESS;
        }
        (Some(arg), None) if !arg.as_encoded_bytes().starts_with(b"-") => launch(Path::new(&arg)),
        _ => Err(Error::Usage),
    };
    let message = match result {
        Ok(()) => {
            eprintln!("Review required. Open review.html in the adjacent .inkroute directory.");
            return ExitCode::SUCCESS;
        }
        Err(Error::Usage) => USAGE,
        Err(Error::Exists) => "output exists; move it before running again",
        Err(Error::Configuration) => {
            "check INKROUTE_VISION and optional INKROUTE_REVCITY / INKROUTE_REVCITY_PIN, INKROUTE_TROCR / INKROUTE_TROCR_PIN and INKROUTE_APS / INKROUTE_APS_PIN"
        }
        Err(Error::InvalidImage) => {
            "expected a regular, bounded, metadata-free grayscale or RGB PNG"
        }
        Err(Error::Cancelled) => "cancelled",
        Err(Error::Failed) => "failed; verify trusted workers, runtime pin and output location",
    };
    eprintln!("inkroute transcribe: {message}");
    ExitCode::FAILURE
}
