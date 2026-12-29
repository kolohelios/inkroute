"""Exercise the macOS launcher, guard and Seatbelt with synthetic data."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

MODEL = "revcity_july_2025.mlmodel"
MAX_CHECKPOINT_BYTES = 16_156_526
CHECKPOINT = b"synthetic\x00checkpoint\n"
CANARY = f"MODEL = {MODEL!r}\nCHECKPOINT = {CHECKPOINT!r}\n" + '''\
print("canary started", flush=True)

import errno
import os
import resource
import socket
import stat
import sys
from pathlib import Path


def denied(label, operation):
    try:
        operation()
    except OSError as exc:
        assert exc.errno in (errno.EACCES, errno.EPERM), (label, exc)
    else:
        raise AssertionError(f"sandbox allowed {label}")


def append(path):
    with path.open("ab") as handle:
        handle.write(b"unexpected write")


assert sys.argv[1:] == ["--inkroute-worker-v1"], sys.argv
runtime = Path(__file__).parent
scratch = runtime.parent / "scratch"
assert Path.cwd() == scratch, Path.cwd()
for name in ("HOME", "TMPDIR"):
    assert os.environ.get(name) == str(scratch), name
# The launcher starts with Rust's cleared env; /bin/bash may add bookkeeping.
expected = {
    "INKROUTE_HOST_PID", "INKROUTE_SCRATCH", "HOME", "TMPDIR",
    "PWD", "OLDPWD", "SHLVL", "_",
}
assert os.environ.keys() <= expected, os.environ.keys() - expected
assert int(os.environ["INKROUTE_HOST_PID"]) > 1

for kind, limit in (
    (resource.RLIMIT_CPU, 85),
    (resource.RLIMIT_CORE, 0),
    (resource.RLIMIT_NOFILE, 128),
    (resource.RLIMIT_FSIZE, 32 * 1024**2),
):
    actual = resource.getrlimit(kind)
    assert actual == (limit, limit), (kind, actual)

checkpoint = Path(MODEL)
mode = checkpoint.lstat().st_mode
assert stat.S_ISREG(mode) and stat.S_IMODE(mode) == 0o400, oct(mode)
assert checkpoint.read_bytes() == CHECKPOINT
denied("checkpoint write", lambda: append(checkpoint))
denied("scratch create", Path("local-canary").touch)
sibling = runtime.parent / "scratch-sibling"
denied("sibling read", sibling.read_bytes)
denied("sibling write", lambda: append(sibling))
denied("runtime write", lambda: (runtime / "unexpected").touch())
link = runtime / "outside-link"
assert link.is_symlink()
denied("symlink read", link.read_bytes)
denied("symlink write", lambda: append(link))
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
    denied("loopback bind", lambda: sock.bind(("127.0.0.1", 0)))

print("canary passed")
'''


def prepare_runtime(adapter, root, worker=CANARY):
    runtime = root / "runtime"
    runtime.mkdir(mode=0o700)
    for name in ("inkroute-revcity", "revcity.sb"):
        shutil.copy2(adapter / name, runtime / name)
    (runtime / "worker.py").write_text(worker, encoding="utf-8")
    (runtime / MODEL).write_bytes(CHECKPOINT)
    subprocess.run(
        [sys.executable, "-IB", "-m", "venv", "--without-pip", str(runtime / "venv")],
        cwd=root,
        env={"HOME": str(root), "TMPDIR": str(root)},
        check=True,
        timeout=30,
    )
    return runtime


def compile_guard(adapter, runtime):
    # Use Apple's toolchain and SDK, not Nix's compiler wrappers or flags.
    subprocess.run(
        ["/usr/bin/xcrun", "--sdk", "macosx", "clang", "-std=c11", "-Wall", "-Wextra",
         "-Werror", "-O2", str(adapter / "guard.c"), "-o", str(runtime / "inkroute-guard-v2")],
        cwd=runtime,
        env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(runtime.parent),
             "TMPDIR": str(runtime.parent)},
        check=True,
        timeout=30,
    )


def main():
    if sys.platform != "darwin" or sys.version_info[:2] != (3, 11):
        raise SystemExit("run with native Nix Python 3.11 on macOS")

    adapter = Path(__file__).resolve().parent
    with TemporaryDirectory(prefix="inkroute-confinement-") as directory:
        root = Path(directory).resolve()
        runtime = prepare_runtime(adapter, root)
        scratch = root / "scratch"
        scratch.mkdir(mode=0o700)
        sibling = root / "scratch-sibling"
        sibling.write_bytes(b"sibling canary")
        (runtime / "outside-link").symlink_to(sibling)
        launcher = runtime / "inkroute-revcity"

        def launch(scratch_path, host_pid=os.getpid()):
            # Mirror the Rust spawn: absolute launcher, cwd /, pipes, no inherited env.
            env = {} if scratch_path is None else {"INKROUTE_SCRATCH": str(scratch_path)}
            if host_pid is not None:
                env["INKROUTE_HOST_PID"] = str(host_pid)
            return subprocess.run(
                [str(launcher), "--inkroute-worker-v1"], cwd="/", env=env,
                input="", capture_output=True, text=True, timeout=15,
            )

        def refuses(label, scratch_path, **kwargs):
            result = launch(scratch_path, **kwargs)
            assert (result.returncode, result.stdout, result.stderr) == (3, "", ""), (
                label, result,
            )

        profile = runtime / "revcity.sb"
        original = profile.read_bytes()
        refuses("missing guard", scratch)
        compile_guard(adapter, runtime)
        profile.unlink()
        refuses("missing profile", scratch)
        profile.write_bytes(original + b"\n")
        refuses("one extra newline in profile", scratch)
        profile.write_bytes(original)
        refuses("missing host PID", scratch, host_pid=None)
        refuses("wrong host PID", scratch, host_pid=os.getpid() + 1)
        assert not list(scratch.iterdir())
        refuses("missing scratch environment", None)
        refuses("missing scratch directory", root / "absent")

        scratch.chmod(0o755)
        refuses("bad scratch permissions", scratch)
        scratch.chmod(0o700)
        entry = scratch / ".dangling-canary"
        entry.symlink_to(root / "absent")
        refuses("nonempty scratch", scratch)
        entry.unlink()

        source = runtime / MODEL
        source.write_bytes(b"")
        refuses("empty checkpoint", scratch)
        with source.open("wb") as handle:
            handle.truncate(MAX_CHECKPOINT_BYTES + 1)
        refuses("oversized checkpoint", scratch)
        assert not list(scratch.iterdir())
        source.write_bytes(CHECKPOINT)

        result = launch(scratch)
        assert result.returncode == 0, result
        assert result.stdout == "canary started\ncanary passed\n", result
        assert not list(scratch.iterdir()), "guard left staged data behind"
        assert source.read_bytes() == CHECKPOINT
        assert sibling.read_bytes() == b"sibling canary"
        assert not (runtime / "unexpected").exists()
    print("RevCity confinement canary passed")


if __name__ == "__main__":
    main()
