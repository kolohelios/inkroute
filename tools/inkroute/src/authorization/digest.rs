use rustix::fs::{open, Mode, OFlags};
use rustix::io::Errno;
use sha2::{Digest, Sha256};
use std::fs::File;
use std::io::{self, Read};
use std::os::unix::fs::MetadataExt;
use std::path::Path;

const MAX_LAUNCHER_BYTES: usize = 64 * 1024 * 1024;

pub(super) fn launcher(path: &Path) -> Option<[u8; 32]> {
    // Open first so a path replaced with a FIFO cannot block before validation.
    let mut file = loop {
        match open(
            path,
            OFlags::RDONLY | OFlags::NONBLOCK | OFlags::CLOEXEC,
            Mode::empty(),
        ) {
            Ok(fd) => break File::from(fd),
            Err(Errno::INTR) => continue,
            Err(_) => return None,
        }
    };
    let before = file.metadata().ok()?;
    let mut remaining = MAX_LAUNCHER_BYTES;
    if !before.is_file() || before.mode() & 0o111 == 0 || before.len() > remaining as u64 {
        return None;
    }

    let mut digest = Sha256::new();
    let mut buf = [0; 64 * 1024];
    loop {
        // Probe one byte past the limit so exactly 64 MiB can still reach EOF.
        let limit = buf.len().min(remaining + 1);
        match file.read(&mut buf[..limit]) {
            Ok(0) => break,
            Ok(n) if n <= remaining => {
                remaining -= n;
                digest.update(&buf[..n]);
            }
            Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
            _ => return None,
        }
    }

    let after = file.metadata().ok()?;
    if after.len() != before.len()
        || after.mode() != before.mode()
        || (after.ctime(), after.ctime_nsec()) != (before.ctime(), before.ctime_nsec())
        || (after.mtime(), after.mtime_nsec()) != (before.mtime(), before.mtime_nsec())
        || before.len() != (MAX_LAUNCHER_BYTES - remaining) as u64
    {
        return None;
    }
    Some(digest.finalize().into())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::mpsc;
    use std::time::Duration;

    struct Scratch(PathBuf);

    impl Scratch {
        fn new() -> Self {
            static NEXT: AtomicUsize = AtomicUsize::new(0);
            loop {
                let path = std::env::temp_dir().join(format!(
                    "inkroute-digest-{}-{}",
                    std::process::id(),
                    NEXT.fetch_add(1, Ordering::Relaxed)
                ));
                match fs::DirBuilder::new().mode(0o700).create(&path) {
                    Ok(()) => return Self(path),
                    Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
                    Err(error) => panic!("create {}: {error}", path.display()),
                }
            }
        }
    }

    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn requires_execute_bit_and_matches_known_digest() {
        let scratch = Scratch::new();
        let path = scratch.0.join("launcher");
        fs::write(&path, b"abc").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        assert_eq!(launcher(&path), None);
        fs::set_permissions(&path, fs::Permissions::from_mode(0o610)).unwrap();
        assert_eq!(
            launcher(&path),
            Some([
                0xba, 0x78, 0x16, 0xbf, 0x8f, 0x01, 0xcf, 0xea, 0x41, 0x41, 0x40, 0xde, 0x5d, 0xae,
                0x22, 0x23, 0xb0, 0x03, 0x61, 0xa3, 0x96, 0x17, 0x7a, 0x9c, 0xb4, 0x10, 0xff, 0x61,
                0xf2, 0x00, 0x15, 0xad,
            ])
        );
    }

    #[test]
    fn rejects_fifo_without_waiting_for_a_writer() {
        let scratch = Scratch::new();
        let path = scratch.0.join("fifo");
        assert!(std::process::Command::new("mkfifo")
            .arg(&path)
            .status()
            .unwrap()
            .success());
        let (tx, rx) = mpsc::channel();
        // Do not join: a regression to blocking open would hang the test runner.
        drop(std::thread::spawn(move || {
            let _ = tx.send(launcher(&path));
        }));
        assert_eq!(
            rx.recv_timeout(Duration::from_secs(5))
                .expect("FIFO digest did not return without a writer"),
            None
        );
    }

    #[test]
    fn sparse_file_size_limit_is_inclusive() {
        let scratch = Scratch::new();
        let path = scratch.0.join("sparse");
        let file = File::create(&path).unwrap();
        file.set_permissions(fs::Permissions::from_mode(0o700))
            .unwrap();
        file.set_len(MAX_LAUNCHER_BYTES as u64 + 1).unwrap();
        assert_eq!(launcher(&path), None);
        file.set_len(MAX_LAUNCHER_BYTES as u64).unwrap();
        assert_eq!(
            launcher(&path),
            Some([
                0x3b, 0x6a, 0x07, 0xd0, 0xd4, 0x04, 0xfa, 0xb4, 0xe2, 0x3b, 0x6d, 0x34, 0xbc, 0x66,
                0x96, 0xa6, 0xa3, 0x12, 0xdd, 0x92, 0x82, 0x13, 0x32, 0x38, 0x5e, 0x5a, 0xf7, 0xc0,
                0x1c, 0x42, 0x13, 0x51,
            ])
        );
    }
}
