"""Per-attempt runtime measurement, not full anti-replacement or user consent."""

import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from consumer import host


_VERIFIER = str(Path(__file__).resolve().parents[1] / "adapters/revcity/runtime_pin.py")


def _absolute_normal(path):
    return (type(path) is str and path.startswith("/") and not path.startswith("//")
            and path == os.path.normpath(path))


def _host_file(path, runtime):
    if not _absolute_normal(path) or runtime == "/":
        return False
    root = os.stat(runtime)
    current = Path("/")
    pending = list(reversed(Path(path).parts[1:]))
    links = 0
    # Check intermediate symlink targets too: an outside alias must not go
    # through the runtime's venv link even if it eventually leaves the tree.
    while pending:
        part = pending.pop()
        if part == "..":
            current = current.parent
            continue
        entry = current / part
        info = entry.lstat()
        if os.path.samestat(info, root):
            return False
        if stat.S_ISLNK(info.st_mode):
            links += 1
            if links > 40:
                return False
            target = entry.readlink()
            if target.is_absolute():
                current = Path("/")
                pending.extend(reversed(target.parts[1:]))
            else:
                pending.extend(reversed(target.parts))
        else:
            current = entry
            if pending and not stat.S_ISDIR(info.st_mode):
                return False
    return current.is_file()


def verify_revcity(worker, pin, *, permit=None):
    """Check a canonical launcher with the trusted host Python and checkout verifier."""
    if type(pin) is not str or not re.fullmatch(r"[0-9a-fA-F]{64}", pin):
        return False
    try:
        if permit is not None and permit.revoked():
            return False
        worker = os.fspath(worker)
        if (not _absolute_normal(worker) or os.path.basename(worker) != "inkroute-revcity"
                or os.path.realpath(worker, strict=True) != worker or not os.path.isfile(worker)):
            return False
        runtime = os.path.dirname(worker)
        executable = sys.executable
        if (not _host_file(executable, runtime) or not _host_file(_VERIFIER, runtime)
                or os.path.realpath(_VERIFIER, strict=True) != _VERIFIER):
            return False
        options = {} if permit is None else {"permit": permit}
        if permit is not None and permit.revoked():
            return False
        output = host.invoke([executable, "-IB", _VERIFIER, "verify", runtime, pin.lower()],
                             b"", 0, timeout=30, **options)
        return (type(output) is bytes and output == b""
                and (permit is None or not permit.revoked()))
    except (OSError, TypeError, ValueError, subprocess.TimeoutExpired):
        return False
