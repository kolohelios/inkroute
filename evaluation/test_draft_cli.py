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
CLASSIFY = "--classify-script"
COMPARE = "--compare-lines"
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
        self.revcity_args = ("--revcity-worker", self.root / "inkroute-revcity",
                             "--revcity-pin", "aB" * 32)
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
            poison = ("PYTHONPATH", "NIX_PYTHONPATH", "PATH",
                      "INKROUTE_DRAFT_ROOT", "INKROUTE_DRAFT_PYTHON")
            env = dict.fromkeys(poison, str(self.root / "poison")) if enabled else {}
            r = self.invoke(*DRAFT, *args, data=self.png, env=env)
            self.assertEqual((r.returncode, r.stderr), (0, b""))
            self.assertTrue(r.stdout.endswith(b"\n"))
            report = json.loads(r.stdout)
            self.assertIs(report["review_required"], True)
            self.assertEqual((report["draft_version"], report["page"], report["detected"]), (1, 7, BOXES))
            self.assertEqual(report["baseline"], "print-grid-v6")
            lines = report["lines"]
            self.assertTrue(all("classification" not in line for line in lines))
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

    def test_classify_script_without_workers_keeps_lines_manual(self):
        result = self.invoke(*DRAFT, CLASSIFY, data=self.png)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertTrue(result.stdout.endswith(b"\n"))
        report = json.loads(result.stdout)
        self.assertIs(report["review_required"], True)
        self.assertEqual((report["draft_version"], report["baseline"], report["detected"]),
                         (1, "script-slant-v2", BOXES))
        lines = report["lines"]
        self.assertEqual([line["pixel_bounds"] for line in lines], BOXES)
        for line in lines:
            classification = line["classification"]
            action = "segment" if classification["kind"] == "unknown" else "manual"
            self.assertEqual((line["action"], line["status"], line["text"], line["attempts"]),
                             (action, "manual", None, []))
            self.assertEqual(classification.keys(), {"kind", "reason", "slant"})
            self.assertIn(classification["kind"], ("print", "cursive_line", "unknown"))
            self.assertIsInstance(classification["reason"], str)
            slant = classification["slant"]
            self.assertTrue(slant is None or type(slant) is int)
        self.assertFalse((self.root / "frames").exists())

    def test_offset_strokes_route_once_and_an_unverified_runtime_never_runs(self):
        page = Image.new("L", (240, 165), 255)
        for y, slope in ((15, 0), (105, 35)):
            for i in range(5):
                for dy in range(44):
                    x = 42 + i * 20 + round(slope * dy / 100)
                    page.paste(32, (x, y + dy, x + 3, y + dy + 1))
        stream = io.BytesIO()
        page.save(stream, format="PNG")
        args = (*DRAFT, CLASSIFY, *self.worker_args)
        result = self.invoke(*args, data=stream.getvalue())
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        upright, inclined = json.loads(result.stdout)["lines"]
        self.assertEqual((upright["classification"]["kind"], upright["engines"]),
                         ("print", ["apple_vision"]))
        self.assertEqual((inclined["classification"]["kind"], inclined["missing"], inclined["attempts"]),
                         ("cursive_line", ["revcity"], []))
        tile = ImageOps.expand(page.crop((42, 15, 125, 59)), 12, fill=255)
        self.assertEqual((self.root / "frames").read_bytes(),
                         struct.pack(">4sII", b"INK1", *tile.size) + tile.tobytes())
        worker = self.root / "inkroute-revcity"
        worker.write_text(f"#!{Path(sys.executable).resolve()} -IB\nfrom pathlib import Path\n"
                          "Path(__file__).with_name('unexpected').touch()\n")
        worker.chmod(0o700)
        result = self.invoke(*args, "--revcity-worker", worker, "--revcity-pin", "a" * 64,
                             data=stream.getvalue())
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, b"", b"inkroute draft: failed\n"))
        self.assertFalse((self.root / "unexpected").exists())

    def test_draft_ignores_isolated_specks_without_changing_worker_pixels(self):
        page = Image.new("L", (113, 210), 255)
        # Each of these 42 rows would add a separate primary proposal without
        # filtering, exceeding the 32-attempt budget. Keep the gutter clear.
        for i in range(42):
            page.putpixel((6 if i % 2 == 0 else 75, 2 + 4 * i), 30)

        page.paste(40, (5, 172, 14, 175))
        page.paste(41, (39, 172, 42, 173))
        page.putpixel((43, 174), 65)  # Punctuation: nearest ink is (41, 172).
        page.putpixel((25, 173), 55)  # Isolated but inside the crop, between glyphs.
        page.putpixel((2, 173), 35)   # Outside the crop, three pixels from the stem.
        page.putpixel((3, 173), 208)  # Exactly 208: not support for the outside dot.
        for x in (9, 18, 27):
            page.paste(207, (x, 187, x + 2, 190))
        page.putpixel((14, 188), 10)  # Inside a faint crop, isolated from its strokes.
        page.paste(42, (9, 198, 39, 200))
        page.paste(43, (68, 176, 102, 179))
        page.paste(44, (72, 202, 113, 206))

        boxes = [[5, 172, 39, 3], [9, 187, 20, 3], [9, 198, 30, 2],
                 [68, 176, 34, 3], [72, 202, 41, 4]]
        stream = io.BytesIO()
        page.save(stream, format="PNG")
        r = self.invoke(*DRAFT, *self.worker_args, data=stream.getvalue())
        self.assertEqual((r.returncode, r.stderr), (0, b""))
        report = json.loads(r.stdout)
        self.assertEqual((report["layout_status"], report["reason"], report["gutter"]),
                         ("Scanned", None, [44, 68]))
        self.assertEqual(report["detected"], boxes)
        self.assertEqual(report["faint"], [boxes[1]])
        lines = report["lines"]
        self.assertEqual([(line["column"], line["pixel_bounds"]) for line in lines],
                         list(zip([1, 1, 1, 2, 2], boxes)))
        for line in lines:
            self.assertEqual((line["status"], line["text"], len(line["attempts"])),
                             ("text", "synthetic candidate", 1))

        expected = bytearray()
        for x, y, w, h in boxes:
            # Crop the unfiltered source and add white, not neighboring page pixels.
            tile = ImageOps.expand(page.crop((x, y, x + w, y + h)), 12, fill=255)
            expected += struct.pack(">4sII", b"INK1", *tile.size) + tile.tobytes()
        self.assertEqual((self.root / "frames").read_bytes(), expected)

    def test_draft_recovers_faint_band_beside_a_singleton_dark_mark(self):
        page = Image.new("L", (44, 22), 255)
        for x in (7, 14, 21):
            page.paste(207, (x, 5, x + 2, 8))
        page.putpixel((11, 6), 55)  # Isolated inside the faint crop.
        mark_x, mark_y = 34, 6
        page.putpixel((mark_x, mark_y), 35)
        page.putpixel((32, 7), 207)  # The mark's only neighbor within radius two.
        page.paste(40, (8, 13, 30, 16))
        boxes = [[7, 5, 16, 3], [8, 13, 22, 3]]

        stream = io.BytesIO()
        page.save(stream, format="PNG")
        r = self.invoke(*DRAFT, *self.worker_args, data=stream.getvalue())
        self.assertEqual((r.returncode, r.stderr), (0, b""))
        report = json.loads(r.stdout)
        self.assertEqual((report["gutter"], report["detected"], report["faint"]), (None, boxes, boxes[:1]))
        self.assertTrue(any(x <= mark_x < x + w and y <= mark_y < y + h
                            for x, y, w, h in report["uncovered"]))
        self.assertEqual([(line["pixel_bounds"], line["status"], len(line["attempts"]))
                          for line in report["lines"]], [(box, "text", 1) for box in boxes])

        expected = bytearray()
        for x, y, w, h in boxes:
            tile = ImageOps.expand(page.crop((x, y, x + w, y + h)), 12, fill=255)
            expected += struct.pack(">4sII", b"INK1", *tile.size) + tile.tobytes()
        self.assertEqual((self.root / "frames").read_bytes(), expected)

    def test_draft_routes_ruled_grid_in_cell_order(self):
        page = Image.new("L", (159, 81), 255)
        horizontal = [[12, 14], [38, 41], [64, 66]]
        vertical = [[23, 25], [62, 65], [105, 107]]
        for top, bottom in horizontal:
            page.paste(145, (23, top, 107, bottom))
        for left, right in vertical:
            page.paste(145, (left, 12, right, 66))

        # The upper-right glyph sits higher than either upper-left glyph;
        # the lower-left cell is empty.
        boxes = [[28, 20, 13, 3], [33, 31, 17, 2], [68, 17, 21, 4], [73, 46, 16, 3]]
        expected = bytearray()
        for shade, (x, y, w, h) in enumerate(boxes, 40):
            page.paste(shade, (x, y, x + w, y + h))
            # Build glyph-only frames independently of the page and its rules.
            tile = ImageOps.expand(Image.new("L", (w, h), shade), 12, fill=255)
            expected += struct.pack(">4sII", b"INK1", *tile.size) + tile.tobytes()

        stream = io.BytesIO()
        page.save(stream, format="PNG")
        r = self.invoke(*DRAFT, *self.worker_args, data=stream.getvalue())
        self.assertEqual((r.returncode, r.stderr), (0, b""))
        report = json.loads(r.stdout)
        self.assertEqual((report["layout_status"], report["reason"], report["gutter"]),
                         ("Scanned", None, None))
        self.assertEqual(report["grid"], dict(horizontal=horizontal, vertical=vertical))
        self.assertEqual(report["detected"], boxes)
        self.assertEqual([(line["cell"], line["pixel_bounds"], line["status"]) for line in report["lines"]],
                         list(zip([[1, 1], [1, 1], [1, 2], [2, 2]], boxes, ["text"] * 4)))
        self.assertEqual((self.root / "frames").read_bytes(), expected)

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

    def test_classify_script_option_validation(self):
        worker = self.root / "inkroute-revcity"
        revcity = ("--revcity-worker", worker)
        pin = ("--revcity-pin", "aB" * 32)
        for args in (
            (*revcity, *pin),
            (CLASSIFY, CLASSIFY),
            (CLASSIFY, "true"),
            (CLASSIFY, *revcity),
            (CLASSIFY, *pin),
            (CLASSIFY, *revcity, *pin, *pin),
            (CLASSIFY, *revcity, *pin, *revcity),
            (CLASSIFY, *revcity, "--revcity-pin"),
            (CLASSIFY, *pin, "--revcity-worker"),
            (CLASSIFY, *revcity, *pin, "--vision-worker", worker),
            *((CLASSIFY, *revcity, "--revcity-pin", invalid)
              for invalid in ("", "0" * 63, "0" * 65, "z" * 64, "０" * 64, "a" * 64 + "\n")),
            *((CLASSIFY, "--revcity-worker", invalid, *pin)
              for invalid in ("inkroute-revcity", "/", self.root / "worker", f"/{worker}",
                              f"{self.root}//inkroute-revcity", f"{self.root}/./inkroute-revcity",
                              f"{self.root}/../inkroute-revcity", f"{worker}/")),
        ):
            with self.subTest(args=args):
                r = self.invoke(*DRAFT, *args, data=self.png)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (2, b"", b"inkroute draft: usage\n"))
        # A well-formed pair passes argument validation without probing for a runtime.
        r = self.invoke(*DRAFT, CLASSIFY, *revcity, *pin, data=b"not a PNG")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (2, b"", b"inkroute draft: invalid_image\n"))

    def test_compare_lines_option_validation(self):
        vision = self.worker_args
        revcity, pin = self.revcity_args[:2], self.revcity_args[2:]
        for args in (
            (*revcity, *pin),
            (COMPARE, *revcity, *pin),
            (COMPARE, *vision, *pin),
            (COMPARE, *vision, *revcity),
            (COMPARE, CLASSIFY, *vision, *revcity, *pin),
            (COMPARE, COMPARE, *vision, *revcity, *pin),
            (COMPARE, "true", *vision, *revcity, *pin),
            (COMPARE, "--vision-worker", "relative", *revcity, *pin),
            (COMPARE, "--vision-worker", revcity[1], *revcity, *pin),
            (COMPARE, *vision, "--revcity-worker", f"/{revcity[1]}", *pin),
            (COMPARE, *vision, "--revcity-worker", self.root / "wrong-name", *pin),
            (COMPARE, *vision, *revcity, "--revcity-pin", "a" * 64 + "\n"),
        ):
            with self.subTest(args=args):
                r = self.invoke(*DRAFT, *args, data=self.png)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (2, b"", b"inkroute draft: usage\n"))
        self.assertFalse((self.root / "frames").exists())

    def test_compare_lines_over_budget_skips_workers(self):
        page = Image.new("L", (35, 90), 255)
        boxes = [[9, 4 + 5 * i, 12, 2] for i in range(17)]
        for x, y, w, h in boxes:
            page.paste(40, (x, y, x + w, y + h))
        stream = io.BytesIO()
        page.save(stream, format="PNG")
        # 17 pairs exceed the 32-attempt limit before resolving the absent RevCity worker.
        result = self.invoke(*DRAFT, COMPARE, *self.worker_args, *self.revcity_args,
                             data=stream.getvalue())
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        report = json.loads(result.stdout)
        self.assertEqual((report["baseline"], report["layout_status"], report["reason"]),
                         ("compare-lines-v2", "Scanned", "attempt_limit"))
        self.assertEqual((report["detected"], report["lines"]), (boxes, []))
        self.assertNotIn("revcity_evidence_version", report)
        enabled = self.invoke(*DRAFT, COMPARE, *self.worker_args, *self.revcity_args,
                              "--revcity-evidence", data=stream.getvalue())
        self.assertEqual((enabled.returncode, enabled.stderr), (0, b""))
        self.assertEqual(json.loads(enabled.stdout), dict(report, revcity_evidence_version=1))
        self.assertFalse((self.root / "frames").exists())

    def test_compare_lines_rejects_invalid_runtime_without_vision_only_output(self):
        control = self.invoke(*DRAFT, *self.worker_args, data=self.png)
        self.assertEqual((control.returncode, control.stderr), (0, b""))
        self.assertEqual([line["text"] for line in json.loads(control.stdout)["lines"]],
                         ["synthetic candidate"] * len(BOXES))
        # A launcher filename alone is not a verified runtime.
        self.revcity_args[1].touch()
        result = self.invoke(*DRAFT, COMPARE, *self.worker_args, *self.revcity_args, data=self.png)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, b"", b"inkroute draft: failed\n"))

    def test_packaged_verifier_reads_trusted_adjacent_files(self):
        package = Path(self.bin).resolve().parents[1] / "lib/inkroute"
        self.assertFalse((package / "consumer").exists())
        verifier = package / "adapters/revcity/runtime_pin.py"
        missing = self.root / "missing-runtime"
        # inspect reads all trusted references before it stats the runtime root.
        # A missing reference must not look like the expected runtime refusal.
        check = """
import runpy
import sys

inspect = runpy.run_path(sys.argv[1])["inspect"]
try:
    inspect(sys.argv[2])
except FileNotFoundError as exc:
    if exc.filename != sys.argv[2]:
        raise
else:
    raise AssertionError("missing runtime was accepted")
"""
        result = subprocess.run([sys.executable, "-IBS", "-c", check, verifier, missing],
                                capture_output=True, cwd=self.cwd, env={}, timeout=10)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))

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
