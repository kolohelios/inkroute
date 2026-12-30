"""Run with INKROUTE_DRAFT_BIN set: python -B -m unittest evaluation.test_deskew_cli."""

from hashlib import sha256
from io import BytesIO
import json
from random import Random
import struct
import unittest

from PIL import Image, ImageOps

from evaluation import test_draft_cli as packaged


DESKEW = "--deskew"


def _png(page):
    with BytesIO() as stream:
        page.save(stream, format="PNG")
        return stream.getvalue()


def _tilted_page(slope, rows=5):
    page = Image.new("L", (640, max(420, 65 * rows + 65)), 255)
    # Well-separated baselines, each with 20 dashes across nearly 500 px.
    for row in range(rows):
        for dash in range(20):
            start = 60 + 25 * dash
            for x in range(start, start + 20):
                y = 55 + 65 * row + round(slope * x / 1000)
                page.paste(32 + row + dash, (x, y, x + 1, y + 5))
    return page


def _shear(source, slope):
    width, height = source.size
    end = (slope * (width - 1) + 500) // 1000
    corrected = Image.new("L", (width, height + abs(end)), 255)
    shifts = [max(0, end) - (slope * x + 500) // 1000 for x in range(width)]
    for x, shift in enumerate(shifts):
        corrected.paste(source.crop((x, 0, x + 1, height)), (x, shift))
    return corrected, shifts


class DeskewCLITests(unittest.TestCase):
    # Reuse the standalone binary and audited fake-worker fixture, not its tests.
    setUp = packaged.DraftCLITests.setUp
    invoke = packaged.DraftCLITests.invoke

    def _report(self, png, *options, env=None):
        result = self.invoke(*packaged.DRAFT, *options, data=png, env=env)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertTrue(result.stdout.endswith(b"\n"))
        return json.loads(result.stdout)

    def _check_wrapper(self, report, source):
        self.assertEqual(report.keys(), {
            "draft_version", "baseline", "review_required", "page", "width", "height",
            "page_sha256", "transform", "source_detected", "draft",
        })
        self.assertEqual((report["draft_version"], report["baseline"], report["page"]),
                         (2, "deskew-v1", 7))
        self.assertIs(report["review_required"], True)
        self.assertEqual((report["width"], report["height"]), source.size)
        self.assertEqual(report["page_sha256"], sha256(source.tobytes()).hexdigest())
        transform = report["transform"]
        self.assertEqual(transform.keys(), {"slope_per_mille", "reason"})
        slope = transform["slope_per_mille"]
        self.assertIs(type(slope), int)
        if slope:
            self.assertEqual(transform["reason"], "corrected")
        else:
            self.assertIn(transform["reason"], {"no_skew", "insufficient_evidence", "size_limit"})

        corrected, shifts = _shear(source, slope)
        draft = report["draft"]
        self.assertEqual((draft["draft_version"], draft["baseline"], draft["page"]),
                         (1, "print-grid-v6", 7))
        self.assertIs(draft["review_required"], True)
        self.assertEqual((draft["width"], draft["height"]), corrected.size)
        self.assertEqual(draft["page_sha256"], sha256(corrected.tobytes()).hexdigest())

        # Invert each corrected box column by column, excluding white fill
        # outside the source raster. Take the tight axis-aligned envelope.
        expected = []
        for x, y, w, h in draft["detected"]:
            columns = [(col, max(0, y - shifts[col]), min(source.height, y + h - shifts[col]))
                       for col in range(x, x + w)]
            columns = [(col, top, end) for col, top, end in columns if top < end]
            self.assertTrue(columns)
            left, right = columns[0][0], columns[-1][0] + 1
            top = min(start for _, start, _ in columns)
            bottom = max(end for _, _, end in columns)
            expected.append([left, top, right - left, bottom - top])
        self.assertEqual(report["source_detected"], expected)
        return corrected

    def test_tilted_pages_use_corrected_pixels_only_when_opted_in(self):
        audit = self.root / "frames"
        poison = str(self.root / "poison")
        env = dict.fromkeys(("PYTHONPATH", "NIX_PYTHONPATH", "PATH"), poison)
        for slope in (80, -80):
            with self.subTest(slope=slope):
                source = _tilted_page(slope)
                png = _png(source)
                ordinary = self._report(png)
                self.assertEqual((ordinary["draft_version"], ordinary["baseline"]), (1, "print-grid-v6"))
                self.assertEqual((ordinary["width"], ordinary["height"]), source.size)
                self.assertEqual(ordinary["page_sha256"], sha256(source.tobytes()).hexdigest())
                self.assertTrue({"transform", "source_detected", "draft"}.isdisjoint(ordinary))
                self.assertFalse(audit.exists())

                report = self._report(png, DESKEW, *self.worker_args, env=env)
                corrected = self._check_wrapper(report, source)
                self.assertGreater(slope * report["transform"]["slope_per_mille"], 0)
                self.assertNotEqual(report["page_sha256"], report["draft"]["page_sha256"])
                draft = report["draft"]
                self.assertEqual(len(draft["detected"]), 5)
                self.assertEqual([line["pixel_bounds"] for line in draft["lines"]], draft["detected"])
                self.assertEqual([(line["status"], line["text"], len(line["attempts"]))
                                  for line in draft["lines"]], [("text", "synthetic candidate", 1)] * 5)

                expected = bytearray()
                for x, y, w, h in draft["detected"]:
                    tile = ImageOps.expand(corrected.crop((x, y, x + w, y + h)), 12, fill=255)
                    expected += struct.pack(">4sII", b"INK1", *tile.size) + tile.tobytes()
                self.assertEqual(audit.read_bytes(), expected)
                audit.unlink()
                corrected_png = _png(corrected)
                self.assertEqual(draft, self._report(corrected_png, *self.worker_args))
                self.assertEqual(audit.read_bytes(), expected)
                audit.unlink()

                if slope > 0:
                    manual = self._report(png, DESKEW)
                    self.assertEqual(manual, dict(report, draft=self._report(corrected_png)))
                    self.assertEqual([line["status"] for line in manual["draft"]["lines"]],
                                     ["manual"] * 5)
                    self.assertFalse(audit.exists())

    def test_attempt_limit_preserves_all_source_detections(self):
        source = _tilted_page(80, rows=33)
        report = self._report(_png(source), DESKEW, *self.worker_args)
        corrected = self._check_wrapper(report, source)
        draft = report["draft"]
        self.assertEqual((draft["layout_status"], draft["reason"], draft["lines"]),
                         ("Scanned", "attempt_limit", []))
        self.assertEqual(len(draft["detected"]), 33)
        self.assertEqual(draft, self._report(_png(corrected), *self.worker_args))
        self.assertFalse((self.root / "frames").exists())

    def test_blank_stays_unchanged_without_vision(self):
        source = Image.new("L", (640, 420), 255)
        png = _png(source)
        report = self._report(png, DESKEW)
        self._check_wrapper(report, source)
        self.assertEqual(report["transform"]["slope_per_mille"], 0)
        self.assertIn(report["transform"]["reason"], {"no_skew", "insufficient_evidence"})
        self.assertEqual(report["source_detected"], [])
        self.assertEqual(report["draft"], self._report(png))
        self.assertEqual(report["draft"]["lines"], [])
        self.assertFalse((self.root / "frames").exists())

    def test_packaged_deskew_matches_frozen_python(self):
        from evaluation import deskew_reference

        def bands(*groups):
            page = Image.new("L", (646, 280), 255)
            for slope, rows in groups:
                for x in range(page.width):
                    if x % 20 < 16:
                        shift = (slope * x + 500) // 1000
                        for row in rows:
                            y = row + shift
                            page.paste(32 + x % 80, (x, y, x + 1, y + 5))
            return page

        rows = (72, 105, 138, 171)
        sparse = Image.new("L", (96, 60), 255)
        sparse.paste(32, (5, 12, 13, 16))
        # Every sampled column has 257 runs, just over the 32,768-edge cap.
        busy = Image.frombytes("L", (128, 514), (b"\x20" * 128 + b"\xff" * 128) * 257)
        cases = [
            # At x=645 the displacement is -64.5, rounded to -64, not -65.
            ("negative-half-ties", bands((-100, rows))),
            ("competing-fits", bands((80, (12, 36, 60)), (-80, (220, 244, 268)))),
            ("sparse", sparse),
            ("edge-cap", busy),
        ]
        cases.extend((f"borderline-{slope}", bands((slope, rows)))
                     for slope in (-13, -12, 12, 13))
        rng = Random(0)
        for slope in (-93, 0, 37, 112):
            page = Image.new("L", (97 + rng.randrange(32), 116), 255)
            for row in (18, 39, 60, 81):
                for x in range(2, page.width - 8, 9):
                    y = row + (slope * x + 500) // 1000 + rng.randrange(-1, 2)
                    page.paste(rng.choice((24, 160, 207, 208)),
                               (x, y, x + rng.randrange(3, 9), y + rng.randrange(2, 6)))
            cases.append((f"generated-{slope}", page))

        for name, source in cases:
            with self.subTest(case=name):
                width, height = source.size
                pixels, corrected_height, slope, reason = deskew_reference.correct(
                    source.tobytes(), width, height, lambda: None)
                report = self._report(_png(source), DESKEW)
                self.assertEqual(report["transform"], {"slope_per_mille": slope, "reason": reason})
                draft = report["draft"]
                self.assertEqual((draft["width"], draft["height"], draft["page_sha256"]),
                                 (width, corrected_height, sha256(pixels).hexdigest()))
                if name == "negative-half-ties":
                    self.assertEqual((slope, reason), (-100, "corrected"))
                    self.assertTrue(draft["detected"])
                self.assertEqual(report["source_detected"], [
                    deskew_reference.source_bounds(box, width, height, slope)
                    for box in draft["detected"]
                ])

    def test_deskew_flag_validation(self):
        revcity, pin = self.revcity_args[:2], self.revcity_args[2:]
        for args in (
            ("draft", "--page", "7", DESKEW),
            (*packaged.DRAFT, DESKEW, DESKEW),
            (*packaged.DRAFT, DESKEW, "true"),
            (*packaged.DRAFT, DESKEW + "=true"),
            (*packaged.DRAFT, DESKEW, packaged.CLASSIFY, *self.worker_args),
            (*packaged.DRAFT, packaged.COMPARE, *self.worker_args, *revcity, *pin, DESKEW),
            (*packaged.DRAFT, DESKEW, *self.worker_args, *revcity),
            (*packaged.DRAFT, DESKEW, *self.worker_args, *pin),
            (*packaged.DRAFT, DESKEW, *self.worker_args, *revcity, *pin),
        ):
            with self.subTest(args=args):
                result = self.invoke(*args, data=self.png)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, b"", b"inkroute draft: usage\n"))
        self.assertFalse((self.root / "frames").exists())
