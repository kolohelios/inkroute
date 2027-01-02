use super::Dispatch;
use crate::worker::{nonblocking, preflight, transient, Group};
use std::io::{Read, Write};
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::{Command, Stdio};
use std::thread::sleep;
use std::time::{Duration, Instant};

const POLL: Duration = Duration::from_millis(2);
const DISCONNECT_GRACE: Duration = Duration::from_secs(2);

#[derive(Clone, Copy)]
pub(super) enum Target {
    Recognizer,
    Verifier,
    Evidence,
    #[cfg(feature = "draft-cli")]
    Handwriting,
    #[cfg(feature = "draft-cli")]
    CloudBroker,
    #[cfg(all(feature = "draft-cli", target_os = "macos"))]
    Historical,
}

pub(super) fn invoke(
    mut command: Command,
    data: &[u8],
    target: Target,
    dispatch: &Dispatch<'_>,
) -> Result<Vec<u8>, ()> {
    // Match the reviewed host: allow CLI startup and cleanup outside the
    // 90-second worker budget. Verification must succeed without stdout.
    let (seconds, limit) = match target {
        Target::Recognizer => (100, 64 * 1024 + 128),
        Target::Verifier => (30, 0),
        Target::Evidence => (90, 64 * 1024),
        #[cfg(feature = "draft-cli")]
        Target::Handwriting => (20, 8192),
        #[cfg(feature = "draft-cli")]
        Target::CloudBroker => (65, 128 * 1024),
        #[cfg(all(feature = "draft-cli", target_os = "macos"))]
        Target::Historical => (55, 64 * 1024),
    };
    let deadline = Instant::now() + Duration::from_secs(seconds);
    if dispatch.revoked() || !preflight(Path::new(command.get_program())).unwrap_or(false) {
        return Err(());
    }
    #[cfg(target_os = "macos")]
    let mut scratch = match target {
        Target::Evidence => Some(crate::worker::Scratch::new().map_err(|_| ())?),
        #[cfg(feature = "draft-cli")]
        Target::Historical => {
            let dir = crate::worker::Scratch::new().map_err(|_| ())?;
            // Supply the path as a sandbox parameter, never profile source.
            let mut wrapped = Command::new("/usr/bin/sandbox-exec");
            wrapped.arg("-D").arg(format!("SCRATCH={}",dir.path.to_str().ok_or(())?))
                .args(["-p", "(version 1)(allow default)(deny network*)(deny process-fork)(deny file-write*)(allow file-write* (subpath (param \"SCRATCH\")))"])
                .arg(command.get_program()).args(command.get_args());
            command = wrapped;
            Some(dir)
        }
        _ => None,
    };
    command
        .env_clear()
        .current_dir("/")
        .process_group(0)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    #[cfg(target_os = "macos")]
    if let Some(dir) = &scratch {
        command
            .env("INKROUTE_SCRATCH", &dir.path)
            .env("INKROUTE_HOST_PID", std::process::id().to_string());
    }
    let child = dispatch
        .authorized(|| {
            if Instant::now() >= deadline {
                return Err(());
            }
            command.spawn().map_err(|_| ())
        })
        .map_err(|_| ())??;
    let mut group = Group::new(child);
    let result = pump(&mut group, data, limit, deadline, dispatch);
    if result.is_err() && matches!(target, Target::Recognizer) {
        // Both pipes have been dropped. Give the CLI a chance to observe
        // reader loss and clean up its separate worker group and scratch.
        let grace = Instant::now() + DISCONNECT_GRACE;
        loop {
            match group.poll_exit() {
                Ok(Some(status)) if status.exited() => break,
                Ok(None) if Instant::now() < grace => sleep(POLL),
                _ => {
                    // Escalation can strand the CLI's separate worker group.
                    // Withhold the page and never start another attempt.
                    dispatch.0.revoke();
                    break;
                }
            }
        }
    }
    if group.cleanup(cfg!(target_os = "macos")).is_err() {
        dispatch.0.revoke();
        return Err(());
    }
    #[cfg(target_os = "macos")]
    if let Some(dir) = scratch.as_mut() {
        dir.cleanup().map_err(|_| dispatch.0.revoke())?;
    }
    if dispatch.revoked() || Instant::now() >= deadline {
        return Err(());
    }
    result
}

fn pump(
    group: &mut Group,
    mut data: &[u8],
    limit: usize,
    deadline: Instant,
    dispatch: &Dispatch<'_>,
) -> Result<Vec<u8>, ()> {
    let (mut input, output) = group.pipes();
    let mut output = output.ok_or(())?;
    nonblocking(&output).map_err(|_| ())?;
    if data.is_empty() {
        input = None;
    } else {
        nonblocking(input.as_ref().ok_or(())?).map_err(|_| ())?;
    }
    let mut bytes = Vec::new();
    let mut buffer = [0; 8192];
    let mut eof = false;
    loop {
        if dispatch.revoked() || Instant::now() >= deadline {
            return Err(());
        }
        let mut progress = false;
        if let Some(pipe) = &mut input {
            let chunk = &data[..data.len().min(65536)];
            match dispatch.authorized(|| pipe.write(chunk)).map_err(|_| ())? {
                Ok(0) => return Err(()),
                Ok(n) => {
                    data = &data[n..];
                    if data.is_empty() {
                        input = None;
                    }
                    progress = true;
                }
                Err(e) if transient(&e) => (),
                Err(_) => return Err(()),
            }
        }
        if !eof {
            let count = buffer.len().min(limit + 1 - bytes.len());
            match output.read(&mut buffer[..count]) {
                Ok(0) => eof = true,
                Ok(n) if bytes.len() + n <= limit => {
                    bytes.extend_from_slice(&buffer[..n]);
                    progress = true;
                }
                Err(e) if transient(&e) => (),
                _ => return Err(()),
            }
        }
        if eof {
            if let Some(status) = group.poll_exit().map_err(|_| ())? {
                return (data.is_empty() && status.exit_status() == Some(0))
                    .then_some(bytes)
                    .ok_or(());
            }
        }
        if !progress {
            sleep(POLL);
        }
    }
}
