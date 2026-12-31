//! Publish a complete bundle with one no-replace rename.

use super::Error;
use rustix::fs::{
    chmodat, fchmod, mkdirat, open, openat, renameat_with, unlinkat, AtFlags, Mode, OFlags,
    RenameFlags,
};
use rustix::io::Errno;
use std::ffi::OsStr;
use std::fs::File;
use std::io::Write;
use std::os::fd::OwnedFd;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};

const NAMES: [&str; 3] = ["transcription.txt", "extraction.json", "review.html"];
const DIR_FLAGS: OFlags = OFlags::RDONLY
    .union(OFlags::DIRECTORY)
    .union(OFlags::CLOEXEC);
static NEXT_STAGE: AtomicU64 = AtomicU64::new(0);

fn destination(path: &Path) -> Result<(&Path, &OsStr), Error> {
    // Path::file_name alone would treat `bundle/.` as `bundle`.
    let name = path
        .as_os_str()
        .as_bytes()
        .rsplit(|&byte| byte == b'/')
        .find(|part| !part.is_empty())
        .ok_or(Error::Failed)?;
    if name == b"." || name == b".." || name.contains(&0) {
        return Err(Error::Failed);
    }
    let parent = path.parent().ok_or(Error::Failed)?;
    let parent = if parent.as_os_str().is_empty() {
        Path::new(".")
    } else {
        parent
    };
    Ok((parent, OsStr::from_bytes(name)))
}

struct Stage<'a> {
    parent: &'a OwnedFd,
    name: String,
    dir: Option<OwnedFd>,
    published: bool,
}

impl<'a> Stage<'a> {
    fn create(
        parent: &'a OwnedFd,
        dest: &OsStr,
        check: &impl Fn() -> Result<(), Error>,
    ) -> Result<Self, Error> {
        // Give the stage a different first digit from the destination so the
        // names cannot alias even on a case-insensitive, normalizing volume.
        let marker = match dest.as_bytes().iter().copied().find(u8::is_ascii_digit) {
            Some(b'0') => 1,
            _ => 0,
        };
        loop {
            check()?;
            let id = NEXT_STAGE.fetch_add(1, Ordering::Relaxed);
            let name = format!(".inkroute-stage-{marker}-{}-{id}", std::process::id());
            match mkdirat(parent, name.as_str(), Mode::RWXU) {
                Ok(()) => {
                    return Ok(Self {
                        parent,
                        name,
                        dir: None,
                        published: false,
                    });
                }
                Err(Errno::EXIST) => continue,
                Err(_) => return Err(Error::Failed),
            }
        }
    }

    fn open(&mut self) -> Result<&OwnedFd, Error> {
        let open_dir = || {
            openat(
                self.parent,
                self.name.as_str(),
                DIR_FLAGS | OFlags::NOFOLLOW,
                Mode::empty(),
            )
        };
        let dir = match open_dir() {
            // An unusually restrictive umask can mask even owner read.
            // If no-follow chmod is unavailable, fail closed and clean up.
            Err(Errno::ACCESS) => {
                chmodat(
                    self.parent,
                    self.name.as_str(),
                    Mode::RWXU,
                    AtFlags::SYMLINK_NOFOLLOW,
                )
                .map_err(|_| Error::Failed)?;
                open_dir()
            }
            result => result,
        }
        .map_err(|_| Error::Failed)?;
        fchmod(&dir, Mode::RWXU).map_err(|_| Error::Failed)?;
        Ok(self.dir.insert(dir))
    }
}

impl Drop for Stage<'_> {
    fn drop(&mut self) {
        if self.published {
            return;
        }
        if let Some(dir) = &self.dir {
            for name in NAMES {
                let _ = unlinkat(dir, name, AtFlags::empty());
            }
        }
        let _ = unlinkat(self.parent, self.name.as_str(), AtFlags::REMOVEDIR);
    }
}

/// The caller must choose a parent that protects the staging entry from
/// tampering. Concurrent creation of the destination is safe regardless.
/// Atomic visibility does not imply crash durability.
pub(super) fn publish(
    dest: &Path,
    text: &[u8],
    json: &[u8],
    html: &[u8],
    check: impl Fn() -> Result<(), Error>,
) -> Result<(), Error> {
    check()?;
    let (parent, name) = destination(dest)?;
    let parent = open(parent, DIR_FLAGS, Mode::empty()).map_err(|_| Error::Failed)?;
    let mut stage = Stage::create(&parent, name, &check)?;
    let dir = stage.open()?;
    let mode = Mode::RUSR | Mode::WUSR;
    let flags = OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::CLOEXEC;
    for (filename, data) in NAMES.into_iter().zip([text, json, html]) {
        check()?;
        let fd = openat(dir, filename, flags, mode).map_err(|_| Error::Failed)?;
        fchmod(&fd, mode).map_err(|_| Error::Failed)?;
        File::from(fd).write_all(data).map_err(|_| Error::Failed)?;
    }

    check()?;
    // Rustix uses RENAME_NOREPLACE on Linux and RENAME_EXCL on macOS.
    // Never fall back to ordinary rename if the kernel/filesystem rejects it.
    renameat_with(
        &parent,
        stage.name.as_str(),
        &parent,
        name,
        RenameFlags::NOREPLACE,
    )
    .map_err(|_| Error::Failed)?;
    stage.published = true;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::Cell;
    use std::fs::{self, DirBuilder};
    use std::os::unix::fs::{symlink, DirBuilderExt, PermissionsExt};
    use std::path::PathBuf;

    struct Root(PathBuf);

    impl Root {
        fn new() -> Self {
            loop {
                let id = NEXT_STAGE.fetch_add(1, Ordering::Relaxed);
                let root = std::env::temp_dir()
                    .join(format!("inkroute-bundle-test-{}-{id}", std::process::id()));
                match DirBuilder::new().mode(0o700).create(&root) {
                    Ok(()) => return Self(root),
                    Err(err) if err.kind() == std::io::ErrorKind::AlreadyExists => continue,
                    Err(err) => panic!("create test root: {err}"),
                }
            }
        }
    }

    impl Drop for Root {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn publishes_only_the_three_private_files() {
        let root = Root::new();
        let dest = root.0.join("bundle");
        let payloads: [&[u8]; 3] = [b"test\n", b"{}", b"<p>test</p>"];
        publish(&dest, payloads[0], payloads[1], payloads[2], || {
            assert!(!dest.exists());
            Ok(())
        })
        .unwrap();
        assert_eq!(fs::read_dir(&root.0).unwrap().count(), 1);
        assert_eq!(fs::read_dir(&dest).unwrap().count(), NAMES.len());
        assert_eq!(
            fs::metadata(&dest).unwrap().permissions().mode() & 0o7777,
            0o700
        );
        for (name, bytes) in NAMES.into_iter().zip(payloads) {
            let path = dest.join(name);
            assert_eq!(fs::read(&path).unwrap().as_slice(), bytes);
            assert_eq!(
                fs::metadata(path).unwrap().permissions().mode() & 0o7777,
                0o600
            );
        }
    }

    #[test]
    fn does_not_replace_existing_entries() {
        let root = Root::new();
        let file = root.0.join("file");
        let link = root.0.join("link");
        let dir = root.0.join("dir");
        fs::write(&file, b"keep").unwrap();
        symlink("missing", &link).unwrap();
        fs::create_dir(&dir).unwrap();
        for dest in [&file, &link, &dir] {
            assert_eq!(publish(dest, b"", b"", b"", || Ok(())), Err(Error::Failed));
        }
        assert_eq!(fs::read(file).unwrap().as_slice(), b"keep");
        assert_eq!(fs::read_link(link).unwrap(), Path::new("missing"));
        assert_eq!(fs::read_dir(dir).unwrap().count(), 0);
        assert_eq!(fs::read_dir(&root.0).unwrap().count(), 3);
    }

    #[test]
    fn destination_created_at_commit_wins() {
        let root = Root::new();
        let dest = root.0.join("bundle");
        let calls = Cell::new(0);
        assert_eq!(
            publish(&dest, b"", b"", b"", || {
                calls.set(calls.get() + 1);
                if calls.get() == NAMES.len() + 3 {
                    fs::create_dir(&dest).unwrap();
                }
                Ok(())
            }),
            Err(Error::Failed)
        );
        assert_eq!(fs::read_dir(&dest).unwrap().count(), 0);
        assert_eq!(fs::read_dir(&root.0).unwrap().count(), 1);
    }

    #[test]
    fn cancellation_at_commit_removes_the_stage() {
        let root = Root::new();
        let dest = root.0.join("bundle");
        let calls = Cell::new(0);
        assert_eq!(
            publish(&dest, b"", b"", b"", || {
                calls.set(calls.get() + 1);
                if calls.get() == NAMES.len() + 3 {
                    Err(Error::Cancelled)
                } else {
                    Ok(())
                }
            }),
            Err(Error::Cancelled)
        );
        assert_eq!(fs::read_dir(&root.0).unwrap().count(), 0);
    }

    #[test]
    fn splits_relative_destinations_without_normalizing_a_final_dot() {
        let bundle = OsStr::new("bundle");
        assert_eq!(
            destination(Path::new("bundle")),
            Ok((Path::new("."), bundle))
        );
        assert_eq!(
            destination(Path::new("../bundle/")),
            Ok((Path::new(".."), bundle))
        );
        assert_eq!(destination(Path::new("bundle/.")), Err(Error::Failed));
        assert_eq!(destination(Path::new("bundle/..")), Err(Error::Failed));
    }
}
