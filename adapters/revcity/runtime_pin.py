"""Read-only pin for a quiescent RevCity runtime. Use trusted Python 3.11 -IB.

inspect ABS_RUNTIME prints the pin; verify ABS_RUNTIME EXPECTED_HEX is silent.
Exit 2 for invalid CLI syntax, 3 for a rejected runtime or pin mismatch.
An initial pin is not authentication and does not cover the Nix closure or OS.
Keep the checkout, path ancestors and runtime trusted through launch; this is
not a filesystem snapshot and does not measure ACLs or extended attributes.
"""

from contextlib import contextmanager
import hashlib
import os
import re
import stat
import sys

CHECKOUT = os.path.dirname(os.path.realpath(__file__))
MATCH = ("inkroute-revcity", "revcity.sb", "macos-arm64.txt", "worker.py")
GUARD = "inkroute-guard-v2"
MODEL = "revcity_july_2025.mlmodel"
MODEL_PIN = (16_156_526, "b8553455110cc5b4ed871655ea3f1637030423c2a2b7c4c001b3b37a00c72f4b")
LINKS = ("venv/bin/python", "venv/bin/python3", "venv/bin/python3.11")
TOP = {*MATCH, GUARD, MODEL, "venv"}
REQUIRED = {
    **dict.fromkeys((*MATCH, GUARD, MODEL, "venv/pyvenv.cfg"), b"F"),
    **dict.fromkeys(("venv", "venv/bin"), b"D"),
    **dict.fromkeys(LINKS, b"L"),
}
NIX_STORE = "/nix/store"
NIX_UID = 0
# Little-endian Mach-O 64-bit, ARM64 (all subtypes = generic), MH_EXECUTE.
ARM64_EXEC = bytes.fromhex("cffaedfe 0c000001 00000000 02000000")
MACH_HEADER_64_SIZE = 32
MAX_GUARD = 16 << 20
MAX_ENTRIES = 200_000
MAX_DEPTH = 40
MAX_FILE = 2 << 30
MAX_BYTES = 8 << 30


def require(condition):
    if not condition:
        raise ValueError


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def stat_at(name, parent=None):
    return os.stat(name, dir_fd=parent, follow_symlinks=False)


@contextmanager
def checked_open(name, parent, info, flags=0):
    fd = os.open(name, flags | os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                 dir_fd=parent)
    try:
        before = stamp(info)
        require(stamp(os.fstat(fd)) == before)
        yield fd
        require(stamp(os.fstat(fd)) == before)
    finally:
        os.close(fd)


def file_pin(name, parent, info, limit, header=b""):
    require(stat.S_ISREG(info.st_mode) and len(header) <= info.st_size <= limit)
    digest = hashlib.sha256()
    with checked_open(name, parent, info) as fd:
        if header:
            require(os.read(fd, len(header)) == header)
            digest.update(header)
        remaining = info.st_size - len(header)
        while remaining:
            data = os.read(fd, min(remaining, 1 << 20))
            require(data)
            digest.update(data)
            remaining -= len(data)
        require(not os.read(fd, 1))
    return info.st_size, digest.hexdigest()


def interpreter_pin(target):
    host = os.uname()
    require((host.sysname, host.machine) == ("Darwin", "arm64"))
    require(re.fullmatch(re.escape(NIX_STORE) +
                        r"/[0-9abcdfghijklmnpqrsvwxyz]{32}-python3-3\.11\.[0-9]+/bin/python3\.11",
                        target))
    require(os.path.realpath(target, strict=True) == target)
    path = target
    for is_dir in (False, True, True):  # executable, bin, Nix package root
        info = stat_at(path)
        require(info.st_uid == NIX_UID and not info.st_mode & 0o7222
                and info.st_mode & stat.S_IXUSR)
        if is_dir:
            require(stat.S_ISDIR(info.st_mode))
        else:
            exe = info
        path = os.path.dirname(path)
    _, digest = file_pin(target, None, exe, 16 << 20, ARM64_EXEC)
    return exe.st_mode, digest.encode("ascii")


def inspect(root):
    require(root.startswith("/") and not root.startswith("//"))
    root = root.rstrip("/")
    require(root and root == os.path.normpath(root) and len(os.fsencode(root)) <= 4096)
    expected = {MODEL: MODEL_PIN}
    for name in MATCH:
        path = os.path.join(CHECKOUT, name)
        expected[name] = file_pin(path, None, stat_at(path), 1 << 20)
    required = REQUIRED.copy()
    digest = hashlib.sha256(b"inkroute-revcity-runtime-v1\0")
    uid = os.geteuid()
    entries = size = 0

    def record(kind, path, mode, payload=b""):
        # Fixed-arity, NUL-delimited records; filesystem names cannot contain NUL.
        digest.update(b"\0".join((kind, os.fsencode(path), b"%04o" % stat.S_IMODE(mode),
                                   payload, b"")))

    def walk(name, parent, path, depth):
        nonlocal entries, size
        require(depth <= MAX_DEPTH)
        info = stat_at(name, parent)
        mode = info.st_mode
        require(info.st_uid == uid)
        if stat.S_ISLNK(mode):
            require(required.pop(path, None) == b"L" and info.st_nlink == 1)
            target = os.readlink(name, dir_fd=parent)
            require(stamp(stat_at(name, parent)) == stamp(info))
            record(b"L", path, mode, os.fsencode(target))
            if path == LINKS[-1]:
                exe_mode, exe_digest = interpreter_pin(target)
                record(b"X", target, exe_mode, exe_digest)
            else:
                require(target == "python3.11")
            return
        require(not mode & 0o7022 and mode & stat.S_IRUSR)
        if stat.S_ISDIR(mode):
            require(required.pop(path, b"D") == b"D" and mode & stat.S_IXUSR)
            require(path or not mode & 0o077)
            record(b"D", path, mode)
            with checked_open(name, parent, info, os.O_DIRECTORY) as fd:
                names = []
                with os.scandir(fd) as listing:
                    for entry in listing:
                        entries += 1
                        require(entries <= MAX_ENTRIES)
                        names.append(entry.name)
                require(path or set(names) == TOP)
                for child in sorted(names, key=os.fsencode):
                    walk(child, fd, f"{path}/{child}" if path else child, depth + 1)
        else:
            require(stat.S_ISREG(mode) and required.pop(path, b"F") == b"F"
                    and info.st_nlink == 1)
            require(path not in (MATCH[0], GUARD) or mode & stat.S_IXUSR)
            size += info.st_size
            require(size <= MAX_BYTES)
            if path == GUARD:
                # Locally built: validate the format and pin the installed bytes.
                require(info.st_size >= MACH_HEADER_64_SIZE)
                pin = file_pin(name, parent, info, MAX_GUARD, ARM64_EXEC)
            else:
                match = expected.get(path)
                require(match is None or info.st_size == match[0])
                pin = file_pin(name, parent, info, MAX_FILE)
                require(match is None or match == pin)
            record(b"F", path, mode, pin[1].encode("ascii"))

    root_info = stat_at(root)
    require(stat.S_ISDIR(root_info.st_mode))
    walk(root, None, "", 0)
    require(not required and stamp(stat_at(root)) == stamp(root_info))
    return digest.hexdigest()


def main(args):
    inspecting = len(args) == 2 and args[0] == "inspect"
    verifying = (len(args) == 3 and args[0] == "verify"
                 and re.fullmatch(r"[0-9a-fA-F]{64}", args[2]))
    if not (inspecting or verifying):
        return 2
    try:
        actual = inspect(args[1])
        if inspecting:
            print(actual)
        else:
            require(actual == args[2].lower())
    except (OSError, ValueError):
        return 3
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
