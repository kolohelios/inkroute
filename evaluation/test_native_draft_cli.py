"""Packaged lifecycle tests: set INKROUTE_DRAFT_BIN and run
python -B -m unittest evaluation.test_native_draft_cli.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
import time
import unittest

from PIL import Image

DRAFT = ("draft", "--allow-synthetic-draft", "--page", "7")
CANCELLED = b"inkroute draft: cancelled\n"
READY = 8
STOP = 4
PARENT = """
import os, subprocess, sys
fd = int(sys.argv[1])
child = subprocess.Popen(sys.argv[2:], stdin=fd)
os.close(fd)
# Exit without touching the child; the test retains the process group for cleanup.
os._exit(0 if sys.stdin.buffer.read(1) == b'x' else 2)
"""


class NativeDraftCLITests(unittest.TestCase):
    def setUp(self):
        binary = os.environ.get("INKROUTE_DRAFT_BIN", "")
        if not binary and not (os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")):
            self.skipTest("set INKROUTE_DRAFT_BIN to the packaged native executable")
        self.assertTrue(os.path.isabs(binary) and os.path.isfile(binary)
                        and os.access(binary, os.X_OK),
                        "set INKROUTE_DRAFT_BIN to an absolute executable")
        self.command = (binary, *DRAFT)
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.png = self.root / "page.png"
        page = Image.new("L", (35, 160), 255)
        self.boxes = [[9, 4 + 5 * i, 12, 2] for i in range(30)]
        for x, y, w, h in self.boxes:
            page.paste(40, (x, y, x + w, y + h))
        page.save(self.png)

    @contextmanager
    def draft(self, **stdio):
        proc = subprocess.Popen(self.command, cwd=self.root, env={}, **stdio)
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=STOP)

    def regular_report(self):
        with (self.png.open("rb") as source, TemporaryFile(dir=self.root) as report,
              TemporaryFile(dir=self.root) as errors):
            with self.draft(stdin=source, stdout=report, stderr=errors) as proc:
                status = proc.wait(timeout=READY)
            errors.seek(0)
            self.assertEqual((status, errors.read()), (0, b""))
            report.seek(0)
            return report.read()

    def test_regular_file_io(self):
        raw = self.regular_report()
        self.assertTrue(raw.endswith(b"\n"))
        report = json.loads(raw)
        self.assertEqual((report["draft_version"], report["page"], report["detected"]),
                         (1, 7, self.boxes))
        self.assertIs(report["review_required"], True)

    def test_direct_parent_loss_during_stalled_stdin(self):
        read_fd, write_fd = os.pipe()
        with (os.fdopen(read_fd, "rb") as source, os.fdopen(write_fd, "wb") as writer,
              TemporaryFile(dir=self.root) as errors):
            os.set_blocking(write_fd, False)
            with self.assertRaises(BlockingIOError):
                while True:
                    os.write(write_fd, bytes(select.PIPE_BUF))
            self.assertFalse(select.select([], [writer], [], 0)[1], "stdin pipe is not full")
            capture, output = socket.socketpair()
            with capture, output:
                parent = subprocess.Popen(
                    (sys.executable, "-IB", "-c", PARENT, str(read_fd), *self.command),
                    cwd=self.root, env={}, stdin=subprocess.PIPE, stdout=output, stderr=errors,
                    pass_fds=(read_fd,), start_new_session=True,
                )
                try:
                    output.close()
                    source.close()
                    # Space in the previously full pipe proves draft reached its input loop.
                    self.assertTrue(select.select([], [writer], [], READY)[1], "stdin was not drained")
                    os.write(parent.stdin.fileno(), b"x")
                    capture.settimeout(STOP)
                    # Keep stdin open: EOF on stdout must come from parent-loss cancellation.
                    self.assertEqual(capture.recv(1), b"")
                    errors.seek(0)
                    self.assertEqual(errors.read(), CANCELLED)
                    self.assertEqual(parent.wait(timeout=STOP), 0)
                finally:
                    # No poll/wait before this on failure: the unreaped session leader
                    # reserves the group ID. Never signal the reparented draft by PID.
                    try:
                        if parent.returncode is None:
                            try:
                                os.killpg(parent.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                            parent.wait(timeout=STOP)
                    finally:
                        parent.stdin.close()

    def test_sigterm_during_stalled_stdout(self):
        full_report = self.regular_report()
        reader, writer = socket.socketpair()
        with (reader, writer, self.png.open("rb") as source,
              TemporaryFile(dir=self.root) as errors):
            # Force backpressure even for this small report, without draining any bytes.
            writer.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 512)
            reader.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 512)
            self.assertTrue(os.get_blocking(writer.fileno()))
            with self.draft(stdin=source, stdout=writer, stderr=errors) as proc:
                deadline = time.monotonic() + READY
                self.assertTrue(select.select([reader], [], [], READY)[0], "no report bytes written")
                while select.select([], [writer], [], 0)[1]:
                    self.assertTrue(proc.poll() is None and time.monotonic() < deadline,
                                    "stdout never stalled")
                    time.sleep(0.01)
                self.assertIsNone(proc.poll(), "draft exited before cancellation")
                self.assertTrue(os.get_blocking(writer.fileno()), "draft changed shared O_NONBLOCK")
                proc.send_signal(signal.SIGTERM)
                self.assertEqual(proc.wait(timeout=STOP), 1)
                self.assertTrue(os.get_blocking(writer.fileno()), "draft left shared O_NONBLOCK set")
            errors.seek(0)
            self.assertEqual(errors.read(), CANCELLED)
            writer.close()
            reader.settimeout(STOP)
            with reader.makefile("rb") as stream:
                partial = stream.read(len(full_report) + 1)
            self.assertGreater(len(partial), 0)
            self.assertLess(len(partial), len(full_report))
            self.assertNotIn(b"\n", partial)
