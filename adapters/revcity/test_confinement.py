"""Exercise the macOS launcher and Seatbelt profile without models or real data."""

import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

CANARY = '''\
print("canary started", flush=True)

import errno
import os
import resource
import socket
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
expected = {"INKROUTE_SCRATCH", "HOME", "TMPDIR", "PWD", "OLDPWD", "SHLVL", "_"}
assert os.environ.keys() <= expected, os.environ.keys() - expected

for kind, limit in (
    (resource.RLIMIT_CPU, 85),
    (resource.RLIMIT_CORE, 0),
    (resource.RLIMIT_NOFILE, 128),
    (resource.RLIMIT_FSIZE, 32 * 1024**2),
):
    actual = resource.getrlimit(kind)
    assert actual == (limit, limit), (kind, actual)

local = Path("local-canary")
local.write_bytes(b"scratch canary")
assert local.read_bytes() == b"scratch canary"
sibling = runtime.parent / "scratch-sibling"
denied("sibling read", sibling.read_bytes)
denied("sibling write", lambda: append(sibling))
denied("runtime write", lambda: (runtime / "unexpected").touch())
link = Path("outside-link")
link.symlink_to(sibling)
denied("symlink read", link.read_bytes)
denied("symlink write", lambda: append(link))
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
    denied("loopback bind", lambda: sock.bind(("127.0.0.1", 0)))

print("canary passed")
'''


def main():
    if sys.platform != "darwin" or sys.version_info[:2] != (3, 11):
        raise SystemExit("run with native Nix Python 3.11 on macOS")

    adapter = Path(__file__).resolve().parent
    with TemporaryDirectory(prefix="inkroute-confinement-") as directory:
        root = Path(directory).resolve()
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        scratch = root / "scratch"
        scratch.mkdir(mode=0o700)
        sibling = root / "scratch-sibling"
        sibling.write_bytes(b"sibling canary")
        launcher = runtime / "inkroute-revcity"
        shutil.copy2(adapter / launcher.name, launcher)
        (runtime / "worker.py").write_text(CANARY, encoding="utf-8")
        subprocess.run(
            [sys.executable, "-IB", "-m", "venv", "--without-pip", str(runtime / "venv")],
            cwd=root,
            env={"HOME": str(root), "TMPDIR": str(root)},
            check=True,
            timeout=30,
        )

        def launch(scratch_path):
            # Mirror the Rust spawn: absolute launcher, cwd /, pipes, no inherited env.
            env = {} if scratch_path is None else {"INKROUTE_SCRATCH": str(scratch_path)}
            return subprocess.run(
                [str(launcher), "--inkroute-worker-v1"], cwd="/", env=env,
                input="", capture_output=True, text=True, timeout=15,
            )

        def refuses(label, scratch_path):
            result = launch(scratch_path)
            assert (result.returncode, result.stdout, result.stderr) == (3, "", ""), (
                label, result,
            )

        profile = runtime / "revcity.sb"
        refuses("missing profile", scratch)
        original = (adapter / profile.name).read_bytes()
        profile.write_bytes(original + b"\n")
        refuses("one extra newline in profile", scratch)
        profile.write_bytes(original)
        refuses("missing scratch environment", None)
        refuses("missing scratch directory", root / "absent")

        scratch.chmod(0o755)
        refuses("bad scratch permissions", scratch)
        scratch.chmod(0o700)
        entry = scratch / ".dangling-canary"
        entry.symlink_to(root / "absent")
        refuses("nonempty scratch", scratch)
        entry.unlink()

        result = launch(scratch)
        assert result.returncode == 0, result
        assert result.stdout == "canary started\ncanary passed\n", result
        assert sibling.read_bytes() == b"sibling canary"
        assert not (runtime / "unexpected").exists()
    print("RevCity confinement canary passed")


if __name__ == "__main__":
    main()
