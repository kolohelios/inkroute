"""Standalone package acceptance; set INKROUTE_DRAFT_BIN to its executable."""
import fcntl
import io
import json
import os
from pathlib import Path
import signal
import select
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from PIL import Image, ImageOps

ALLOW = "--allow-synthetic-draft"
DRAFT = ("draft", ALLOW, "--page", "7")
BOXES = [[5, 4, 39, 3], [9, 14, 30, 2], [68, 8, 34, 3], [72, 18, 41, 4]]
WORKER = """
import fcntl, sys, time
from pathlib import Path
assert sys.argv[1:] == ['--inkroute-worker-v1']
root = Path(__file__).parent
with (root / 'frames').open('ab') as audit:
    audit.write(sys.stdin.buffer.read())
if (root / 'block').exists():
    with (root / 'active').open('wb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        (root / 'ready').touch()
        time.sleep(15)
print('{"version":1,"text":"synthetic candidate"}')
"""


class DraftCLITests(unittest.TestCase):
    def setUp(self):
        self.bin = os.environ.get("INKROUTE_DRAFT_BIN", "")
        if not self.bin and not (os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")):
            self.skipTest("set INKROUTE_DRAFT_BIN to the packaged draft executable")
        self.assertTrue(os.path.isabs(self.bin) and os.path.isfile(self.bin)
                        and os.access(self.bin, os.X_OK), "set INKROUTE_DRAFT_BIN to an absolute executable")
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.cwd = self.root / "empty"
        self.cwd.mkdir()
        poison = self.root / "poison"
        poison.mkdir()
        for module in ("consumer", "PIL", "sitecustomize"):
            (poison / f"{module}.py").write_text("raise RuntimeError('poisoned import')\n")
        worker = self.root / "worker"
        worker.write_text(f"#!{Path(sys.executable).resolve(strict=True)} -IB\n{WORKER}")
        worker.chmod(0o700)
        self.worker_args = ("--vision-worker", worker)
        self.page = Image.new("L", (113, 23), 255)
        for i, (x, y, w, h) in enumerate(BOXES):
            self.page.paste(40 + i, (x, y, x + w, y + h))
        stream = io.BytesIO()
        self.page.save(stream, format="PNG")
        self.png = stream.getvalue()

    def invoke(self, *args, data=b"", env=None):
        return subprocess.run([self.bin, *args], input=data, capture_output=True,
                              cwd=self.cwd, env=env or {}, timeout=10)

    def test_draft_with_and_without_worker(self):
        expected = bytearray()
        for x, y, w, h in BOXES:
            tile = ImageOps.expand(self.page.crop((x, y, x + w, y + h)), 12, fill=255)
            expected += struct.pack(">4sII", b"INK1", *tile.size) + tile.tobytes()
        audit = self.root / "frames"
        for enabled in (False, True):
            args = self.worker_args if enabled else ()
            env = (dict.fromkeys(("PYTHONPATH", "NIX_PYTHONPATH", "PATH"), str(self.root / "poison"))
                   if enabled else {})
            r = self.invoke(*DRAFT, *args, data=self.png, env=env)
            self.assertEqual((r.returncode, r.stderr), (0, b""))
            self.assertTrue(r.stdout.endswith(b"\n"))
            report = json.loads(r.stdout)
            self.assertIs(report["review_required"], True)
            self.assertEqual((report["draft_version"], report["page"], report["detected"]), (1, 7, BOXES))
            lines = report["lines"]
            self.assertEqual([(line["column"], line["pixel_bounds"]) for line in lines],
                             list(zip([1, 1, 2, 2], BOXES)))
            if enabled:
                self.assertEqual(audit.read_bytes(), expected)
                self.assertEqual([(line["status"], line["text"]) for line in lines],
                                 [("text", "synthetic candidate")] * 4)
            else:
                self.assertFalse(audit.exists())
                for line in lines:
                    self.assertEqual((line["action"], line["status"], line["text"], line["attempts"]),
                                     ("manual", "manual", None, []))

    def test_rejections(self):
        for args in (("draft", "--page", "7"), DRAFT[:-1], (*DRAFT[:-1], "0"),
                     (*DRAFT[:-1], "4294967296"), (*DRAFT, ALLOW), (*DRAFT, "--vision-worker", "relative")):
            with self.subTest(args=args):
                r = self.invoke(*args, data=self.png)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (2, b"", b"inkroute draft: usage\n"))
        for image in (b"", b"not a PNG", self.png[:24], self.png + b"trailing",
                      bytes(8 * 1024 * 1024 + 1)):
            r = self.invoke(*DRAFT, *self.worker_args, data=image)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (2, b"", b"inkroute draft: invalid_image\n"))
        self.assertFalse((self.root / "frames").exists())

    def test_configured_missing_worker_is_not_manual_or_a_retry(self):
        result = self.invoke(*DRAFT, "--vision-worker", self.root / "missing", data=self.png)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        lines = json.loads(result.stdout)["lines"]
        self.assertEqual(len(lines), 4)
        for line in lines:
            self.assertEqual((line["status"], line["text"]), ("unavailable", None))
            attempt, = line["attempts"]
            self.assertIsNone(attempt["worker_sha256"])

    def test_planner_passthrough(self):
        r = self.invoke("--version")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"inkroute 0.1.0\n", b""))
        region = dict(id="line", kind="print", bbox=[0, 0, 10000, 10000])
        request = dict(version=1, page=7, available=[], regions=[region])
        r = self.invoke("plan", data=json.dumps(request).encode())
        self.assertEqual((r.returncode, r.stderr), (0, b""))
        step = dict(region=region, action="manual", engines=[], missing=["apple_vision"])
        self.assertEqual(json.loads(r.stdout), dict(version=1, page=7, policy="local-lines-v1",
                                                   review_required=True, steps=[step]))

    def test_sigint_while_waiting_for_input_eof(self):
        # Fill a pipe *before* launch. Its becoming writable proves the CLI
        # has installed its handlers and started draining the input.
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd, 'rb') as reader, os.fdopen(write_fd, 'wb') as writer:
            os.set_blocking(writer.fileno(), False)
            with self.assertRaises(BlockingIOError):
                while True:
                    os.write(writer.fileno(), bytes(select.PIPE_BUF))
            with subprocess.Popen([self.bin, *DRAFT], cwd=self.cwd, env={}, stdin=reader,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
                try:
                    self.assertTrue(select.select([], [writer], [], 8)[1])
                    proc.send_signal(signal.SIGINT)
                    self.assertEqual(proc.communicate(timeout=4), (b"", b"inkroute draft: cancelled\n"))
                    self.assertEqual(proc.returncode, 1)
                    self.assertTrue(os.get_blocking(reader.fileno()))
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def test_sigterm_revokes_active_worker(self):
        (self.root / "block").touch()
        with subprocess.Popen([self.bin, *DRAFT, *self.worker_args], cwd=self.cwd, env={},
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                proc.stdin.write(self.png)
                proc.stdin.close()
                deadline = time.monotonic() + 8
                while not (self.root / "ready").exists():
                    self.assertTrue(proc.poll() is None and time.monotonic() < deadline, "worker never ready")
                    time.sleep(0.01)
                proc.send_signal(signal.SIGTERM)
                proc.stdin = None
                self.assertEqual(proc.communicate(timeout=4), (b"", b"inkroute draft: cancelled\n"))
                self.assertEqual(proc.returncode, 1)
                with (self.root / "active").open("rb") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                if proc.poll() is None:
                    proc.kill()
