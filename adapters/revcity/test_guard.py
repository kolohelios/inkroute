"""Synthetic guard regression: nix develop .#revcity --command python3.11 -IB adapters/revcity/test_guard.py"""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import select
import shutil
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

MODEL = "revcity_july_2025.mlmodel"
CHECKPOINT = b"synthetic guard checkpoint\n"
READY = b"ready\n"
STAGING = b"stage\n"
DEADLINE = 8

WORKER = f'''\
import errno
import os
from pathlib import Path
import select
import stat
import sys

# Do not mistake a worker assertion for guard exit 1.
sys.excepthook = lambda *_: os._exit(42)
assert sys.argv[1:] == ["--inkroute-worker-v1"]
assert Path.cwd() == Path(os.environ["INKROUTE_SCRATCH"])
model = Path({MODEL!r})
mode = model.lstat().st_mode
assert stat.S_ISREG(mode) and stat.S_IMODE(mode) == 0o400
assert model.read_bytes() == {CHECKPOINT!r}
for path in (model, Path("must-not-create")):
    try:
        with path.open("ab"):
            pass
    except OSError as exc:
        assert exc.errno in (errno.EACCES, errno.EPERM), exc
    else:
        raise AssertionError(f"sandbox allowed opening {{path}} for writing")
os.write(1, {READY!r})
# Stay alive on an open stdin, with a fallback even if the harness fails.
assert select.select([0], [], [], 20)[0]
command = os.read(0, 1)
if command == b"5":
    sys.exit(5)
assert command == b""
'''

# The CLI requires a valid worker reply, not the direct-launch READY handshake.
CROP = b"\x00\xff"
FRAME = b"INK1\0\0\0\x02\0\0\0\x01" + CROP
CLI_REPLY = b'{"version":1,"text":"synthetic"}\n'
CLI_WORKER = f'''\
import os
from pathlib import Path
import sys
import time

assert sys.argv[1:] == ["--inkroute-worker-v1"]
assert Path({MODEL!r}).read_bytes() == {CHECKPOINT!r}
assert sys.stdin.buffer.read() == {FRAME!r}
os.write(1, {CLI_REPLY!r})
time.sleep(20)  # Finite fallback; neither test waits for normal completion.
'''

# Simulate a missed peak without changing wait4 or the guard's other live checks.
MASK_SAMPLED_RSS = '''\
#undef proc_pidinfo
#include <libproc.h>

int mask_sampled_rss(int pid, int flavor, uint64_t arg, void *buf, int size)
{
    int n = proc_pidinfo(pid, flavor, arg, buf, size);
    if (flavor == PROC_PIDTASKALLINFO && n == (int)sizeof(struct proc_taskallinfo))
        ((struct proc_taskallinfo *)buf)->ptinfo.pti_resident_size = 0;
    return n;
}
'''

# Pause the first checkpoint read after the stage file has been created.
PAUSE_STAGING = r'''
#undef read
#include <errno.h>
#include <poll.h>
#include <unistd.h>

ssize_t pause_staging(int fd, void *buf, size_t size)
{
    static int paused;
    if (!paused) {
        paused = 1;
        struct pollfd input = {.fd = STDIN_FILENO, .events = POLLIN};
        char command;
        if (write(STDOUT_FILENO, "stage\n", 6) != 6 || poll(&input, 1, 20000) != 1 ||
            read(STDIN_FILENO, &command, 1) != 1 || command != 'G') {
            errno = EIO;
            return -1;
        }
    }
    return read(fd, buf, size);
}
'''

# Only the inner unlinks the staged checkpoint. Fail its subsequent outer-PID
# query, leaving admission, worker supervision and the outer's host checks real.
FAIL_CLEANUP_PARENT_QUERY = f'''\
#undef proc_pidinfo
#undef unlinkat
#include <libproc.h>
#include <string.h>
#include <unistd.h>

static int stage_unlinked;

int note_stage_unlink(int fd, const char *path, int flags)
{{
    int rc = unlinkat(fd, path, flags);
    if (rc == 0 && flags == 0 && strcmp(path, "{MODEL}") == 0)
        stage_unlinked = 1;
    return rc;
}}

int fail_cleanup_parent_query(int pid, int flavor, uint64_t arg, void *buf, int size)
{{
    if (stage_unlinked && flavor == PROC_PIDTBSDINFO && pid == getppid())
        return 0;
    return proc_pidinfo(pid, flavor, arg, buf, size);
}}
'''

PARENT = '''\
import os
import select
import signal
import subprocess
import sys

control = int(sys.argv[1])
env = dict(os.environ, INKROUTE_HOST_PID=str(os.getpid()))
signal.signal(signal.SIGCHLD, signal.SIG_DFL)
child = subprocess.Popen(sys.argv[2:], cwd="/", env=env, close_fds=True)
if control < 0:
    sys.exit(child.wait())
# Either handshake proves the launcher has execed the guard.
command = os.read(control, 1) if select.select([control], [], [], 20)[0] else b""
if command not in (b"K", b"S") or child.poll() is not None:
    sys.exit(42)
# Signal only our unreaped direct child, never the process group.
os.kill(child.pid, signal.SIGKILL)
# No wait between signals during inference. During staging, confirm outer
# death before the harness lets the paused checkpoint read proceed.
if command == b"S" and child.wait(timeout=5) != -signal.SIGKILL:
    sys.exit(42)
os.kill(os.getpid(), signal.SIGKILL)
'''


@contextmanager
def launch(runtime, scratch, *, via_parent=False, control_fd=-1):
    scratch.mkdir(mode=0o700)
    args = [str(runtime / "inkroute-revcity"), "--inkroute-worker-v1"]
    env = {"INKROUTE_SCRATCH": str(scratch)}
    if via_parent or control_fd >= 0:
        args = [sys.executable, "-IB", "-c", PARENT, str(control_fd), *args]
    else:
        env["INKROUTE_HOST_PID"] = str(os.getpid())
    proc = subprocess.Popen(args, cwd="/", env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE,
                            pass_fds=(control_fd,) if control_fd >= 0 else ())
    try:
        yield proc
    finally:
        # Release any waiting worker before resorting to killing our own child.
        proc.stdin.close()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
        finally:
            proc.stdout.close()


def remaining(deadline):
    return max(0, deadline - time.monotonic())


def read_pipe(proc, deadline):
    fd = proc.stdout.fileno()
    assert select.select([fd], [], [], remaining(deadline))[0], "stdout timed out"
    return os.read(fd, len(READY))  # The handshake is a single small write.


def expect_output(proc, expected, deadline):
    actual = read_pipe(proc, deadline)
    assert actual == expected, (expected, actual)


def expect_exit(proc, expected, deadline):
    actual = proc.wait(timeout=remaining(deadline))
    assert actual == expected, (expected, actual)


def check_lock(runtime, root):
    first, second = root / "first", root / "second"
    with launch(runtime, first) as holder:
        expect_output(holder, READY, time.monotonic() + DEADLINE)
        # Separate scratch directories, but precisely the same checkpoint inode.
        with launch(runtime, second) as contender:
            deadline = time.monotonic() + DEADLINE
            expect_exit(contender, 3, deadline)
            expect_output(contender, b"", deadline)
        assert holder.poll() is None, "lock holder exited during contention"
        assert (first / MODEL).read_bytes() == CHECKPOINT
        holder.stdin.close()
        deadline = time.monotonic() + DEADLINE
        expect_exit(holder, 0, deadline)
        expect_output(holder, b"", deadline)
    for scratch in (first, second):
        assert not list(scratch.iterdir()), scratch


def check_parent_death(runtime, scratch):
    with launch(runtime, scratch, via_parent=True) as parent:
        expect_output(parent, READY, time.monotonic() + DEADLINE)
        assert parent.poll() is None, "synthetic parent exited before SIGKILL"
        deadline = time.monotonic() + DEADLINE
        parent.kill()  # Only our unreaped direct child, never the guard or worker.
        expect_exit(parent, -signal.SIGKILL, deadline)
        # Keep stdin open so the worker cannot exit through its normal EOF path.
        expect_output(parent, b"", deadline)
        while scratch.exists() and remaining(deadline):
            time.sleep(min(0.02, remaining(deadline)))
        assert not scratch.exists(), "guard left scratch after parent death"


def check_dual_death(runtime, scratch, *, staging=False):
    listener, trigger = socket.socketpair()
    stage = scratch / MODEL
    with listener, trigger, launch(runtime, scratch, control_fd=listener.fileno()) as parent:
        listener.close()
        expect_output(parent, STAGING if staging else READY, time.monotonic() + DEADLINE)
        assert stage.read_bytes() == (b"" if staging else CHECKPOINT)
        assert model_locked(runtime), "guard did not hold checkpoint lock at handshake"
        assert not select.select([parent.stdout], [], [], 0)[0], "guard did not stay busy"

        deadline = time.monotonic() + DEADLINE
        trigger.sendall(b"S" if staging else b"K")
        expect_exit(parent, -signal.SIGKILL, deadline)
        if staging:
            # The paused inner must still hold the source lease even though
            # both its outer parent and the requesting host have died.
            assert model_locked(runtime), "checkpoint lock lost before recovery"
            parent.stdin.write(b"G")
            parent.stdin.flush()
        # Keep stdin open: the only acceptable output after the handshake is EOF.
        expect_output(parent, b"", deadline)
        while remaining(deadline):
            if not scratch.exists() and not model_locked(runtime):
                break
            time.sleep(min(0.02, remaining(deadline)))
        else:
            raise AssertionError("reaper left scratch/stage or checkpoint lock after dual death")
        assert not stage.exists(), "reaper left staged checkpoint after dual death"
    if not staging:
        check_completion(runtime, scratch, 0)


def check_completion(runtime, scratch, expected, *, command=b""):
    deadline = time.monotonic() + DEADLINE
    with launch(runtime, scratch) as proc:
        expect_output(proc, READY, deadline)
        proc.stdin.write(command)
        proc.stdin.close()
        expect_exit(proc, expected, deadline)
        expect_output(proc, b"", deadline)
    assert not list(scratch.iterdir()), scratch


def check_limit(runtime, scratch, expected, *, wall_ms=None):
    start = time.monotonic()
    deadline = start + DEADLINE
    with launch(runtime, scratch) as proc:
        if wall_ms is not None:
            expect_output(proc, READY, deadline)
        expect_exit(proc, expected, deadline)
        if wall_ms is not None:
            assert time.monotonic() - start >= wall_ms / 1000, "wall limit tripped early"
        output = read_pipe(proc, deadline)
        if wall_ms is None and output == READY:  # RSS may trip before Python starts.
            output = read_pipe(proc, deadline)
        assert output == b"", output
    assert not list(scratch.iterdir()), scratch


def model_locked(runtime):
    with (runtime / MODEL).open("rb") as model:
        try:
            fcntl.flock(model, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def check_cleanup_parent_error(runtime, scratch, *, nonempty=False):
    unexpected = scratch / ".unexpected"
    marker = b"leave this entry alone\n"
    with launch(runtime, scratch) as proc:
        deadline = time.monotonic() + DEADLINE
        expect_output(proc, READY, deadline)
        # The launcher requires empty scratch at admission; add this only
        # while the worker is waiting for EOF, before the stage is unlinked.
        if nonempty:
            unexpected.write_bytes(marker)
        output, _ = proc.communicate(timeout=remaining(deadline))
        assert output == CLI_REPLY, "worker did not send its successful reply"
        expect_exit(proc, 1, deadline)

    assert not model_locked(runtime), "cleanup error left the checkpoint locked"
    assert not (scratch / MODEL).exists(), "cleanup error left the staged checkpoint"
    if nonempty:
        assert unexpected.is_file() and unexpected.read_bytes() == marker, (
            "cleanup error did not preserve the unexpected scratch entry"
        )
    else:
        assert not scratch.exists(), "cleanup error left empty scratch"


def check_cli(binary, runtime, scratch_parent, crop, *, forced_death):
    scratch_parent.mkdir(mode=0o700)
    timeout_ms = "20000" if forced_death else "2000"
    args = [str(binary), "--worker", str(runtime / "inkroute-revcity"),
            "--width", "2", "--height", "1", "--timeout-ms", timeout_ms]
    with crop.open("rb") as stdin:
        proc = subprocess.Popen(args, env={"TMPDIR": str(scratch_parent)},
                                stdin=stdin, stdout=subprocess.PIPE)
    try:
        deadline = time.monotonic() + DEADLINE
        while remaining(deadline):
            assert proc.poll() is None, "recognition exited before guard admission"
            try:
                staged = any(path.read_bytes() == CHECKPOINT
                             for path in scratch_parent.glob(f"*/{MODEL}"))
            except FileNotFoundError:
                staged = False
            if staged and model_locked(runtime):
                break
            time.sleep(min(0.02, remaining(deadline)))
        else:
            raise AssertionError("guard did not stage and lock the checkpoint")

        deadline = time.monotonic() + DEADLINE
        if forced_death:
            assert proc.poll() is None, "recognition exited before SIGKILL"
            proc.kill()  # Only our unreaped direct CLI child, not the guard or worker.
        output, _ = proc.communicate(timeout=remaining(deadline))
        if forced_death:
            assert proc.returncode == -signal.SIGKILL, proc.returncode
            assert output == b"", "recognition emitted output after SIGKILL"
        else:
            assert proc.returncode == 0, proc.returncode
            assert json.loads(output) == {"version": 1, "status": "timeout", "text": None}

        while True:
            scratch_left = any(scratch_parent.iterdir())
            lock_held = model_locked(runtime)
            if not scratch_left and not lock_held:
                break
            delay = remaining(deadline)
            if not delay:
                failures = []
                if scratch_left:
                    failures.append("guard left recognition scratch")
                if lock_held:
                    failures.append("guard left the checkpoint locked")
                raise AssertionError("; ".join(failures))
            time.sleep(min(0.02, delay))
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)
        proc.stdout.close()


def main():
    host = os.uname()
    if (host.sysname, host.machine, sys.version_info[:2]) != ("Darwin", "arm64", (3, 11)):
        raise SystemExit("run with native Nix Python 3.11 on macOS")

    configured = os.environ.get("INKROUTE_RECOGNIZE_TEST_BIN")
    binary = None
    if configured is not None:
        binary = Path(configured).resolve()
        if not binary.is_file() or not os.access(binary, os.X_OK) or not binary.stat().st_size:
            raise SystemExit("INKROUTE_RECOGNIZE_TEST_BIN must name a nonempty executable file")

    adapter = Path(__file__).resolve().parent
    with TemporaryDirectory(prefix="inkroute-guard-") as directory:
        root = Path(directory).resolve()
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        for name in ("inkroute-revcity", "revcity.sb", "macos-arm64.txt"):
            shutil.copy2(adapter / name, runtime / name)
        (runtime / MODEL).write_bytes(CHECKPOINT)
        (runtime / "worker.py").write_text(WORKER, encoding="utf-8")
        env = {"HOME": str(root), "TMPDIR": str(root), "PATH": "/usr/bin:/bin"}
        subprocess.run(
            [sys.executable, "-IB", "-m", "venv", "--without-pip", "--symlinks",
             str(runtime / "venv")], cwd=root, env=env, check=True, timeout=30,
        )

        def build(*defines):
            output = root / "guard-build"
            subprocess.run(
                ["/usr/bin/xcrun", "--sdk", "macosx", "clang", "-std=c11", "-Wall",
                 "-Wextra", "-Werror", "-O2", *defines, str(adapter / "guard.c"),
                 "-o", str(output)],
                cwd=root, env=env, check=True, timeout=30,
            )
            output.replace(runtime / "inkroute-guard-v2")

        build()
        check_lock(runtime, root)
        check_parent_death(runtime, root / "orphaned")
        check_dual_death(runtime, root / "dual-loss")
        check_completion(runtime, root / "child-exit-5", 1, command=b"5")

        gate = root / "pause_staging.c"
        gate.write_text(PAUSE_STAGING, encoding="utf-8")
        build("-Dread=pause_staging", str(gate))
        check_dual_death(runtime, root / "staging-loss", staging=True)

        low_rss = "-DRSS_LIMIT_BYTES=1048576"
        build(low_rss)
        check_limit(runtime, root / "rss", 5)

        shim = root / "mask_sampled_rss.c"
        shim.write_text(MASK_SAMPLED_RSS, encoding="utf-8")
        peak_only = ("-Dproc_pidinfo=mask_sampled_rss", str(shim))
        build(*peak_only)
        check_completion(runtime, root / "peak-under-limit", 0)
        build(*peak_only, low_rss)
        check_completion(runtime, root / "peak-over-limit", 5)

        wall_ms = 2000
        build(f"-DWALL_MS={wall_ms}")
        check_limit(runtime, root / "wall", 1, wall_ms=wall_ms)

        shim = root / "fail_cleanup_parent_query.c"
        shim.write_text(FAIL_CLEANUP_PARENT_QUERY, encoding="utf-8")
        build("-Dunlinkat=note_stage_unlink", "-Dproc_pidinfo=fail_cleanup_parent_query",
              str(shim))
        (runtime / "worker.py").write_text(
            WORKER + f"os.write(1, {CLI_REPLY!r})\n", encoding="utf-8")
        check_cleanup_parent_error(runtime, root / "cleanup-empty")
        check_cleanup_parent_error(runtime, root / "cleanup-nonempty", nonempty=True)

        if binary is not None:
            build()
            (runtime / "worker.py").write_text(CLI_WORKER, encoding="utf-8")
            crop = root / "synthetic.raw"
            crop.write_bytes(CROP)
            check_cli(binary, runtime, root / "cli-killed", crop, forced_death=True)
            check_cli(binary, runtime, root / "cli-timeout", crop, forced_death=False)
        assert (runtime / MODEL).read_bytes() == CHECKPOINT
    print("RevCity guard regression passed")


if __name__ == "__main__":
    main()
