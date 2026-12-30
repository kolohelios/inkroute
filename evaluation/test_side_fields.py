"""Synthetic side-field fixture and benchmark tests; no launcher is run."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evaluation import field_pairs, side_fields
from evaluation.page_fixtures import FONTS, SIZE, pages
from evaluation.page_runner import BASELINE


def _fixtures(native=False):
    return {key: (image, refs, links) for key, image, refs, links
            in side_fields.side_field_pages(native=native)}


class SideFieldFixtureTests(unittest.TestCase):
    def check_positive_geometry(self, fixtures):
        for key, n in (("side_three_rows", 3), ("side_four_rows", 4)):
            with self.subTest(fixture=key):
                image, refs, links = fixtures[key]
                labels, values = refs[:n], refs[n:]
                self.assertEqual((image.mode, image.size, len(refs)), ("L", SIZE, 2 * n))
                self.assertEqual(links, tuple((i, i + n) for i in range(n)))
                self.assertGreaterEqual(max(ref["box"][2] for ref in labels), 160)
                self.assertTrue(all(len(ref["text"]) <= 8 for ref in labels))
                self.assertTrue(all(12 <= len(ref["text"]) <= 22 for ref in values))
                for column, x in ((labels, 70), (values, 450)):
                    boxes = [ref["box"] for ref in column]
                    self.assertTrue(all(abs(box[0] - x) <= 5 for box in boxes))
                    for (_, y, _, h), (_, next_y, _, next_h) in zip(boxes, boxes[1:]):
                        self.assertGreaterEqual(next_y - (y + h), max(h, next_h))
                for label, value in zip(labels, values, strict=True):
                    _, y, w, h = label["box"]
                    _, v, width, height = value["box"]
                    self.assertGreaterEqual(2 * (min(y + h, v + height) - max(y, v)),
                                            min(h, height))
                    self.assertGreaterEqual(width, 1.8 * w)
                gutter_start = max(x + w for x, _, w, _ in (ref["box"] for ref in labels))
                gutter_end = min(ref["box"][0] for ref in values)
                self.assertGreaterEqual(gutter_end - gutter_start, SIZE[0] // 12)
                self.assertEqual(image.crop((gutter_start, 0, gutter_end, SIZE[1])).getextrema(),
                                 (255, 255))

    def test_portable_fixtures(self):
        fixtures = _fixtures()
        self.assertEqual(len(fixtures), side_fields.FIXTURE_COUNT)
        self.check_positive_geometry(fixtures)
        negatives = {key: len(refs) for key, (_, refs, links) in fixtures.items() if not links}
        self.assertEqual(negatives, {"aligned_prose": 6, "parallel_verse": 6,
                                    "birth_certificate": 6, "census": 9,
                                    "aligned_short_fragments": 8})
        _, positive, _ = fixtures["side_four_rows"]
        _, missing, links = fixtures["missing_side_value"]
        self.assertEqual(links, ((0, 4), (2, 5), (3, 6)))
        self.assertEqual(missing, positive[:5] + positive[6:])
        for key, image, refs in pages(native=False):
            if key in {"census", "birth_certificate"}:
                actual_image, actual_refs, _ = fixtures[key]
                self.assertEqual((actual_image.tobytes(), actual_refs), (image.tobytes(), refs))
        for key in ("aligned_prose", "aligned_short_fragments"):
            _, refs, _ = fixtures[key]
            n = len(refs) // 2
            for label, value in zip(refs[:n], refs[n:], strict=True):
                self.assertEqual(label["box"][1], value["box"][1])
                self.assertLessEqual(abs(label["box"][3] - value["box"][3]), 3)

    @unittest.skipUnless(all((FONTS / f).is_file() for f in ("Arial.ttf", "Apple Chancery.ttf")),
                         "requires macOS fixture fonts")
    def test_native_positive_geometry(self):
        self.check_positive_geometry(_fixtures(native=True))


class SideFieldBenchmarkTests(unittest.TestCase):
    def test_shared_benchmark_invokes_only_side_fields_and_counts_links(self):
        directory = self.enterContext(TemporaryDirectory())
        launcher = Path(directory) / "synthetic-launcher"
        launcher.write_bytes(b"launcher")
        launcher.chmod(0o700)
        fixtures = _fixtures()
        by_hash = {sha256(image.tobytes()).hexdigest(): (key, refs, links)
                   for key, (image, refs, links) in fixtures.items()}

        def draft(binary, image, vision, *, side_fields):
            self.assertEqual((binary, vision, side_fields), (launcher, None, True))
            digest = sha256(image.tobytes()).hexdigest()
            key, refs, links = by_hash[digest]
            lines = []
            if key in {"side_three_rows", "aligned_short_fragments"}:
                lines = [dict(id=f"line-{i + 1}", pixel_bounds=ref["box"], text=None,
                              cell=None, status="manual", attempts=[])
                         for i, ref in enumerate(refs)]
                predictions = links or tuple((i, i + 4) for i in range(4))
            else:
                predictions = ()
            pairs = [dict(label_line_id=lines[i]["id"], value_line_id=lines[j]["id"])
                     for i, j in predictions]
            return dict(draft_version=1, side_fields_version=1, baseline=BASELINE, page_sha256=digest,
                        layout_status="Scanned" if lines else "Unsplit",
                        reason=None if lines else "unsplit", lines=lines,
                        detected=[line["pixel_bounds"] for line in lines], side_fields=pairs), 5

        with patch.object(field_pairs, "invoke", side_effect=draft) as invoke:
            result = side_fields.benchmark(launcher)
        self.assertEqual(invoke.call_count, 8)
        self.assertEqual((result["protocol"], result["side_fields_version"], result["elapsed_ms"]),
                         ("synthetic-side-fields-v1", 1, 40))
        self.assertEqual(result["totals"]["side_fields"],
                         dict(reference_pairs=10, emitted_pairs=7, pair_tp=3, pair_fp=4, pair_fn=7))
        self.assertNotIn("field_pairs", result["totals"])
        self.assertNotIn("char", result["totals"])

    def test_cli_accepts_vision_and_hides_paths_on_failure(self):
        launcher, worker = Path("/fake/launcher"), Path("/fake/worker")
        argv = [str(launcher), "--vision", str(worker)]
        with (patch.object(side_fields, "benchmark", return_value={"pages": []}) as run,
              redirect_stdout(StringIO()) as output):
            side_fields.main(argv)
        run.assert_called_once_with(launcher, worker)
        self.assertEqual(json.loads(output.getvalue()), {"pages": []})
        with (patch.object(side_fields, "benchmark", side_effect=RuntimeError(str(worker))),
              redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as diagnostic,
              self.assertRaises(SystemExit) as stopped):
            side_fields.main(argv)
        self.assertEqual(stopped.exception.code, 1)
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(diagnostic.getvalue(), "side-fields benchmark failed\n")
