use crate::Failure;
use rustix::fs::{fcntl_getfl, fcntl_setfl, open, Mode, OFlags};
use rustix::io::Errno;
use rustix::process::{
    kill_process_group, test_kill_process_group, waitid, Pid, Signal, WaitId, WaitIdOptions,
    WaitIdStatus,
};
use serde::Deserialize;
use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::os::fd::AsFd;
#[cfg(target_os = "macos")]
use std::os::unix::fs::{DirBuilderExt, MetadataExt, PermissionsExt};
use std::os::unix::process::CommandExt;
use std::path::Path;
#[cfg(target_os = "macos")]
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

const MAX_REPLY: usize = 64 * 1024;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reply {
    version: u8,
    text: String,
}

pub(crate) fn decode(bytes: &[u8]) -> Result<Option<String>, Failure> {
    // Serde also accepts a positional array for a struct.
    if bytes.iter().find(|b| !b.is_ascii_whitespace()) != Some(&b'{') {
        return Err(Failure::Malformed);
    }
    let reply: Reply = serde_json::from_slice(bytes).map_err(|_| Failure::Malformed)?;
    if reply.version != 1 {
        return Err(Failure::Malformed);
    }
    Ok((!reply.text.is_empty()).then_some(reply.text))
}

pub(crate) struct Group {
    child: Child,
    owns_pid: bool,
}

impl Group {
    pub(crate) fn new(child: Child) -> Self {
        Self {
            child,
            owns_pid: true,
        }
    }

    #[cfg(feature = "local-recognition")]
    pub(crate) fn pipes(
        &mut self,
    ) -> (
        Option<std::process::ChildStdin>,
        Option<std::process::ChildStdout>,
    ) {
        (self.child.stdin.take(), self.child.stdout.take())
    }

    /// Observe exit without releasing the group leader's PID before cleanup.
    pub(crate) fn poll_exit(&mut self) -> io::Result<Option<WaitIdStatus>> {
        if !self.owns_pid {
            return Err(Errno::CHILD.into());
        }
        let flags = WaitIdOptions::EXITED | WaitIdOptions::NOHANG | WaitIdOptions::NOWAIT;
        match waitid(WaitId::Pid(Pid::from_child(&self.child)), flags) {
            Err(Errno::INTR) => Ok(None),
            Err(Errno::CHILD) => {
                // We no longer own the PID; Drop must not signal it.
                self.owns_pid = false;
                Err(Errno::CHILD.into())
            }
            result => result.map_err(Into::into),
        }
    }

    pub(crate) fn cleanup(&mut self, confirm_group_gone: bool) -> io::Result<()> {
        if !self.owns_pid {
            return Ok(());
        }
        // Cancellation can skip the normal exit poll. Never signal after an
        // observed ECHILD. The embedding host must still reserve reaping for us.
        let observed = self.poll_exit();
        if !std::mem::replace(&mut self.owns_pid, false) {
            return observed.map(|_| ());
        }
        // NOWAIT leaves the leader unreaped, reserving its PID until we wait.
        // Signal before reaping, and never signal this PGID again afterward.
        let pid = Pid::from_child(&self.child);
        let signal = loop {
            match kill_process_group(pid, Signal::KILL) {
                Err(Errno::INTR) => continue,
                result => break result,
            }
        };
        loop {
            match self.child.wait() {
                Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                result => result?,
            };
            break;
        }
        if confirm_group_gone && matches!(signal, Ok(()) | Err(Errno::PERM | Errno::SRCH)) {
            // A killed helper can still be exiting after the leader is reaped.
            // Darwin can report EPERM for a zombie-only group. Probe with
            // signal zero only: a reused PGID is never sent a signal.
            let deadline = Instant::now() + Duration::from_millis(100);
            while Instant::now() < deadline {
                match test_kill_process_group(pid) {
                    Err(Errno::SRCH) => return Ok(()),
                    Ok(()) | Err(Errno::INTR | Errno::PERM) => (),
                    Err(error) => return Err(error.into()),
                }
                let remaining = deadline.saturating_duration_since(Instant::now());
                std::thread::sleep(remaining.min(Duration::from_millis(2)));
            }
            return Err(io::Error::other(
                "worker process group disappearance not confirmed",
            ));
        }
        match signal {
            Ok(()) | Err(Errno::SRCH) => Ok(()),
            Err(error) => Err(error.into()),
        }
    }
}

impl Drop for Group {
    fn drop(&mut self) {
        // Allow the same bounded group-exit grace before scratch removal on
        // macOS cancellation and failure. There is already no usable result.
        let _ = self.cleanup(cfg!(target_os = "macos"));
    }
}

#[test]
fn cleanup_kills_the_entire_group() {
    use std::os::unix::process::ExitStatusExt;

    // Make the helper a direct child of the test so we can observe its exit
    // status without relying on an orphan's PID or the system reaper.
    let leader = Group::new(
        Command::new("sleep")
            .arg("5")
            .process_group(0)
            .spawn()
            .unwrap(),
    );
    let mut helper = Command::new("sleep")
        .arg("5")
        .process_group(leader.child.id() as i32)
        .spawn()
        .unwrap();
    drop(leader);
    assert_eq!(helper.wait().unwrap().signal(), Some(Signal::KILL.as_raw()));
}

pub(crate) fn nonblocking(fd: impl AsFd) -> rustix::io::Result<()> {
    fcntl_setfl(&fd, fcntl_getfl(&fd)? | OFlags::NONBLOCK)
}

pub(crate) fn transient(error: &io::Error) -> bool {
    matches!(
        error.kind(),
        io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted
    )
}

const FORMAT_PREFIX_BYTES: usize = 256;

fn supported_format(prefix: &[u8]) -> bool {
    #[cfg(target_os = "linux")]
    if prefix.starts_with(b"\x7fELF") {
        return true;
    }
    #[cfg(target_os = "macos")]
    if matches!(
        prefix.get(..4),
        // Native MH_MAGIC_64, FAT_MAGIC, and FAT_MAGIC_64. The loader
        // checks architecture and validates the rest of the binary.
        Some(b"\xcf\xfa\xed\xfe" | b"\xca\xfe\xba\xbe" | b"\xca\xfe\xba\xbf")
    ) {
        return true;
    }

    let Some(shebang) = prefix.strip_prefix(b"#!") else {
        return false;
    };
    let line = match shebang.iter().position(|&byte| byte == b'\n') {
        Some(end) => &shebang[..end],
        None if prefix.len() < FORMAT_PREFIX_BYTES => shebang,
        None => return false, // Do not accept a truncated shebang line.
    };
    let interpreter = line
        .split(|&byte| matches!(byte, b' ' | b'\t'))
        .find(|token| !token.is_empty());
    !line.contains(&0)
        && interpreter
            .is_some_and(|path| path.starts_with(b"/") && !path.iter().any(u8::is_ascii_control))
}

#[test]
fn scripts_require_an_explicit_absolute_interpreter() {
    assert!(supported_format(b"#!/bin/sh\nexit 0\n"));
    assert!(supported_format(b"#! \t/bin/sh -e\n"));
    assert!(!supported_format(b"exit 0\n"));
    assert!(!supported_format(b"#!bin/sh\n"));
    assert!(!supported_format(b"#! \t\n"));
    assert!(!supported_format(b"#!/bin/sh\0\n"));

    let mut truncated = [b'x'; FORMAT_PREFIX_BYTES];
    truncated[..3].copy_from_slice(b"#!/");
    assert!(!supported_format(&truncated));
}

pub(crate) fn preflight(executable: &Path) -> io::Result<bool> {
    // This is a format guard, not a trust check: the host must pin the path
    // and file against replacement or modification through spawn.
    if !executable.is_absolute() || !fs::metadata(executable)?.is_file() {
        return Ok(false);
    }
    // Avoid blocking on a FIFO at open and check the opened file before reading.
    let file = File::from(open(
        executable,
        OFlags::RDONLY | OFlags::CLOEXEC | OFlags::NONBLOCK | OFlags::NOCTTY,
        Mode::empty(),
    )?);
    if !file.metadata()?.is_file() {
        return Ok(false);
    }
    let mut prefix = Vec::with_capacity(FORMAT_PREFIX_BYTES);
    file.take(FORMAT_PREFIX_BYTES as u64)
        .read_to_end(&mut prefix)?;
    Ok(supported_format(&prefix))
}

#[cfg(target_os = "macos")]
pub(crate) struct Scratch {
    pub(crate) path: PathBuf,
    removed: bool,
}

#[cfg(target_os = "macos")]
impl Scratch {
    pub(crate) fn new() -> io::Result<Self> {
        let parent = fs::canonicalize(std::env::temp_dir())?;
        let meta = parent.metadata()?;
        // Do not create scratch where other users could replace its entry.
        if !meta.is_dir()
            || (meta.uid() != 0 && meta.uid() != rustix::process::geteuid().as_raw())
            || (meta.mode() & 0o022 != 0 && meta.mode() & 0o1000 == 0)
        {
            return Err(io::Error::from(io::ErrorKind::PermissionDenied));
        }
        let mut random = File::open("/dev/urandom")?;
        for _ in 0..8 {
            let mut bytes = [0; 16];
            random.read_exact(&mut bytes)?;
            let path = parent.join(format!("inkroute-{:032x}", u128::from_ne_bytes(bytes)));
            // A single mkdir makes the entry private from the outset and
            // never adopts an existing entry (including a symlink).
            match fs::DirBuilder::new().mode(0o700).create(&path) {
                Ok(()) => {
                    let scratch = Self {
                        path,
                        removed: false,
                    };
                    // A restrictive umask may have removed owner permissions.
                    fs::set_permissions(&scratch.path, fs::Permissions::from_mode(0o700))?;
                    return Ok(scratch);
                }
                Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
                Err(error) => return Err(error),
            }
        }
        Err(io::Error::from(io::ErrorKind::AlreadyExists))
    }

    pub(crate) fn cleanup(&mut self) -> io::Result<()> {
        while !self.removed {
            match fs::remove_dir_all(&self.path) {
                Ok(()) => self.removed = true,
                Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
                Err(error) => return Err(error),
            }
        }
        Ok(())
    }
}

#[cfg(target_os = "macos")]
impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = self.cleanup();
    }
}

pub(super) fn run(
    executable: &Path,
    mut frame: &[u8],
    timeout: Duration,
    cancelled: &AtomicBool,
) -> Result<Option<String>, Failure> {
    let start = Instant::now();
    let check = || {
        if cancelled.load(Ordering::Relaxed) {
            Err(Failure::Cancelled)
        } else if start.elapsed() >= timeout {
            Err(Failure::Timeout)
        } else {
            Ok(())
        }
    };
    check()?;
    if !preflight(executable).map_err(|_| Failure::Unavailable)? {
        return Err(Failure::Unavailable);
    }
    check()?;
    let mut command = Command::new(executable);
    command
        .arg("--inkroute-worker-v1")
        .env_clear()
        .current_dir("/")
        .process_group(0)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    // Declared before Group so the pipes close and Group kills/reaps before
    // scratch is removed, even on an early return or unwind.
    #[cfg(target_os = "macos")]
    let mut scratch = {
        let scratch = Scratch::new().map_err(|_| Failure::Unavailable)?;
        command
            .env("INKROUTE_SCRATCH", &scratch.path)
            .env("INKROUTE_HOST_PID", std::process::id().to_string());
        check()?;
        scratch
    };
    let mut group = Group::new(command.spawn().map_err(|_| Failure::Unavailable)?);
    let mut input = group.child.stdin.take();
    let mut output = group.child.stdout.take().ok_or(Failure::Failed)?;
    nonblocking(input.as_ref().ok_or(Failure::Failed)?).map_err(|_| Failure::Failed)?;
    nonblocking(&output).map_err(|_| Failure::Failed)?;

    // Pump both directions: a worker can fill stdout before reading stdin, or
    // leave a pipe open in a descendant. Neither may block the deadline check.
    let mut reply = Vec::new();
    let mut buffer = [0; 8192];
    loop {
        check()?;
        let mut progress = false;
        if let Some(pipe) = &mut input {
            match pipe.write(frame) {
                Ok(0) => return Err(Failure::Failed),
                Ok(n) => {
                    progress = true;
                    frame = &frame[n..];
                    if frame.is_empty() {
                        input = None;
                    }
                }
                Err(e) if transient(&e) => (),
                Err(e) if e.kind() == io::ErrorKind::BrokenPipe => input = None,
                Err(_) => return Err(Failure::Failed),
            }
        }
        match output.read(&mut buffer) {
            Ok(0) => {
                if let Some(status) = group.poll_exit().map_err(|_| Failure::Failed)? {
                    let result = match status.exit_status() {
                        Some(0) if frame.is_empty() => decode(&reply),
                        Some(3) => Err(Failure::Unavailable),
                        Some(4) => Err(Failure::Truncated),
                        _ => Err(Failure::Failed),
                    };
                    if result.is_ok() {
                        drop(input);
                        drop(output);
                        group
                            .cleanup(cfg!(target_os = "macos"))
                            .map_err(|_| Failure::Failed)?;
                        #[cfg(target_os = "macos")]
                        scratch.cleanup().map_err(|_| Failure::Failed)?;
                        check()?;
                    }
                    return result;
                }
            }
            Ok(n) => {
                if reply.len() + n > MAX_REPLY {
                    return Err(Failure::Truncated);
                }
                reply.extend_from_slice(&buffer[..n]);
                progress = true;
            }
            Err(e) if transient(&e) => (),
            Err(_) => return Err(Failure::Failed),
        }
        if !progress {
            std::thread::sleep(Duration::from_millis(2));
        }
    }
}
