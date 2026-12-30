use crate::authorization::normal;
use std::ffi::OsString;
use std::fs::{self, Metadata};
use std::os::unix::fs::MetadataExt;
use std::path::{Component, Path, PathBuf};

pub(super) fn runtime<'a>(worker: &'a Path, python: &Path, verifier: &Path) -> Option<&'a Path> {
    if !normal(worker) || worker.file_name()? != "inkroute-revcity" {
        return None;
    }
    let root = worker.parent()?;
    if root == Path::new("/") || !physical_file(worker) {
        return None;
    }
    let tree = fs::metadata(root).ok()?;
    (tree.is_dir()
        && host_file(python, &tree).is_some()
        && host_file(verifier, &tree).is_some()
        && physical_file(verifier))
    .then_some(root)
}

fn physical_file(path: &Path) -> bool {
    fs::canonicalize(path).is_ok_and(|resolved| resolved.as_os_str() == path.as_os_str())
        && fs::metadata(path).is_ok_and(|info| info.is_file())
}

fn push_parts(pending: &mut Vec<OsString>, path: &Path) {
    pending.extend(path.components().rev().filter_map(|part| match part {
        Component::Normal(name) => Some(name.to_owned()),
        Component::ParentDir => Some("..".into()),
        _ => None,
    }));
}

fn host_file(path: &Path, tree: &Metadata) -> Option<()> {
    if !normal(path) {
        return None;
    }
    let mut current = PathBuf::from("/");
    let mut pending = Vec::new();
    push_parts(&mut pending, path);
    let mut links = 0;
    // Inspect every hop; the final target alone can hide a trip through the
    // runtime (for example, through a venv symlink back to host Python).
    while let Some(part) = pending.pop() {
        if part == ".." {
            current.pop();
            continue;
        }
        let entry = current.join(part);
        let info = fs::symlink_metadata(&entry).ok()?;
        if (info.dev(), info.ino()) == (tree.dev(), tree.ino()) {
            return None;
        }
        if info.is_symlink() {
            links += 1;
            if links > 40 {
                return None;
            }
            let target = fs::read_link(&entry).ok()?;
            if target.is_absolute() {
                current = PathBuf::from("/");
            }
            push_parts(&mut pending, &target);
        } else {
            if !pending.is_empty() && !info.is_dir() {
                return None;
            }
            current = entry;
        }
    }
    // Check the original spelling too: components() can hide a trailing slash
    // or dot in a link target that actually requires a directory.
    fs::metadata(path).ok()?.is_file().then_some(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{symlink, DirBuilderExt};
    use std::sync::atomic::{AtomicUsize, Ordering};

    struct Scratch(PathBuf);

    impl Scratch {
        fn new() -> Self {
            static NEXT: AtomicUsize = AtomicUsize::new(0);
            let base = std::env::temp_dir().canonicalize().unwrap();
            loop {
                let dir = base.join(format!(
                    "inkroute-paths-{}-{}",
                    std::process::id(),
                    NEXT.fetch_add(1, Ordering::Relaxed)
                ));
                match fs::DirBuilder::new().mode(0o700).create(&dir) {
                    Ok(()) => return Self(dir),
                    Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
                    Err(error) => panic!("create {}: {error}", dir.display()),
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
    fn launcher_must_be_a_physical_normal_file_below_root() {
        let scratch = Scratch::new();
        let base = &scratch.0;
        let tree = base.join("runtime");
        let worker = tree.join("inkroute-revcity");
        let python = base.join("python3");
        let verifier = base.join("verify.py");
        fs::create_dir_all(tree.join("child")).unwrap();
        for file in [&worker, &python, &verifier, &tree.join("wrong")] {
            fs::write(file, b"").unwrap();
        }
        symlink(&tree, base.join("alias")).unwrap();
        fs::create_dir(base.join("other")).unwrap();
        symlink(&worker, base.join("other/inkroute-revcity")).unwrap();
        fs::create_dir_all(base.join("dir/inkroute-revcity")).unwrap();

        assert_eq!(runtime(&worker, &python, &verifier), Some(tree.as_path()));
        for bad in [
            tree.join("wrong"),
            "inkroute-revcity".into(),
            "./inkroute-revcity".into(),
            format!("/{}", worker.display()).into(),
            format!("{}//inkroute-revcity", tree.display()).into(),
            tree.join("./inkroute-revcity"),
            tree.join("child/../inkroute-revcity"),
            base.join("alias/inkroute-revcity"),
            base.join("other/inkroute-revcity"),
            base.join("inkroute-revcity"),
            base.join("dir/inkroute-revcity"),
            format!("{}/", worker.display()).into(),
            "/inkroute-revcity".into(),
        ] {
            assert_eq!(runtime(&bad, &python, &verifier), None, "{bad:?}");
        }
    }

    #[test]
    fn host_paths_must_stay_outside_and_only_python_may_use_links() {
        let scratch = Scratch::new();
        let base = &scratch.0;
        let tree = base.join("runtime");
        let worker = tree.join("inkroute-revcity");
        let inside = tree.join("fake.py");
        let inner_python = tree.join("venv/bin/python3");
        let python = base.join("bin/python3");
        let verifier = base.join("verify.py");
        fs::create_dir_all(inner_python.parent().unwrap()).unwrap();
        fs::create_dir_all(python.parent().unwrap()).unwrap();
        for file in [&worker, &inside, &python, &verifier] {
            fs::write(file, b"").unwrap();
        }
        symlink(&python, &inner_python).unwrap();
        symlink(&inside, base.join("inside-alias")).unwrap();
        symlink(&inner_python, base.join("venv-alias")).unwrap();
        symlink("runtime/../bin", base.join("through-runtime")).unwrap();
        symlink("bin", base.join("outside-dir")).unwrap();
        symlink("outside-dir/python3", base.join("outside-python")).unwrap();
        symlink(&verifier, base.join("verifier-alias")).unwrap();
        symlink("loop", base.join("loop")).unwrap();

        let outside = base.join("outside-python");
        assert_eq!(runtime(&worker, &outside, &verifier), Some(tree.as_path()));
        for bad in [
            inner_python,
            base.join("inside-alias"),
            base.join("venv-alias"),
            base.join("through-runtime/python3"),
            base.join("bin/./python3"),
            base.join("loop"),
            base.join("bin"),
            base.join("missing"),
            "python3".into(),
            "".into(),
        ] {
            assert_eq!(runtime(&worker, &bad, &verifier), None, "{bad:?}");
        }
        for bad in [
            inside,
            base.join("inside-alias"),
            base.join("verifier-alias"),
        ] {
            assert_eq!(runtime(&worker, &python, &bad), None, "{bad:?}");
        }
    }
}
