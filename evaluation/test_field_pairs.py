"""Field-pair fixture and benchmark accounting without running a launcher."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation import field_pairs
from evaluation.page_fixtures import pages
from evaluation.page_runner import BASELINE


def _box(i):
    return [10, 10 * i, 20, 6]


_REFERENCE = [dict(box=_box(i), text=text, field="other", style="print", cell=None)
              for i, text in enumerate(("Alpha", "Beta Gamma", "Delta", "Epsilon", "Zeta"))]
_LINKS = ((0, 1), (2, 3))


def _draft(*links, texts=None, boxes=None):
    # Deliberately offset the line IDs from the reference indices.
    lines = [dict(id=f"line-{i + 9}", pixel_bounds=(boxes or {}).get(i, slot["box"]),
                  text=(texts or {}).get(i, slot["text"]), cell=None, status="text", attempts=[])
             for i, slot in enumerate(_REFERENCE)]
    return dict(detected=[line["pixel_bounds"] for line in lines], lines=lines,
                field_pairs=[dict(label_line_id=lines[a]["id"], value_line_id=lines[b]["id"])
                             for a, b in links])


def _refusal(image):
    return dict(draft_version=1, field_pairs_version=1, baseline=BASELINE,
                page_sha256=sha256(image.tobytes()).hexdigest(),
                layout_status="Unsplit", reason="unsplit", detected=[], lines=[], field_pairs=[])


class FieldPairScoreTests(unittest.TestCase):
    def assert_counts(self, report, tp, fp, fn, exact):
        self.assertEqual(field_pairs.score_field_pairs(_REFERENCE, _LINKS, report, native=True),
                         dict(reference_pairs=2, emitted_pairs=tp + fp,
                              pair_tp=tp, pair_fp=fp, pair_fn=fn, text_exact_pairs=exact))

    def test_exact_text_requires_both_normalized_strings(self):
        self.assert_counts(_draft(*_LINKS, texts={0: " ＡＬＰＨＡ ", 1: "beta\tGAMMA"}), 2, 0, 0, 2)
        for texts in ({0: "Wrong"}, {1: "Wrong"}, {0: None}, {1: " \t"},
                      {0: "Alpha Beta", 1: "Gamma"}):
            with self.subTest(texts=texts):
                self.assert_counts(_draft(*_LINKS, texts=texts), 2, 0, 0, 1)

    def test_directed_links_and_extra_predictions(self):
        self.assert_counts(_draft((1, 0), (2, 3)), 1, 1, 1, 1)
        self.assert_counts(_draft((0, 1), (3, 4)), 1, 1, 1, 1)
        self.assert_counts(_draft(*_LINKS, (0, 1)), 2, 1, 0, 2)
        self.assertEqual(field_pairs.score_field_pairs(_REFERENCE, (), _draft((0, 1))),
                         dict(reference_pairs=0, emitted_pairs=1, pair_tp=0, pair_fp=1, pair_fn=0))

    def test_link_credit_uses_localized_alignment(self):
        self.assert_counts(_draft(*_LINKS, boxes={0: [12, 1, 20, 6]}), 2, 0, 0, 2)
        for box in ([27, 0, 20, 6], [10, 0, 20, 16]):
            with self.subTest(box=box):
                self.assert_counts(_draft(*_LINKS, boxes={0: box}), 1, 1, 1, 1)

    def test_refusal_keeps_expected_links_with_or_without_detections(self):
        for detected in ([], [slot["box"] for slot in _REFERENCE]):
            self.assert_counts(dict(lines=[], detected=detected, field_pairs=[]), 0, 0, 2, 0)


class FieldPairBenchmarkTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.binary = Path(tmp) / "synthetic-launcher"
        self.binary.write_bytes(b"launcher")
        self.binary.chmod(0o700)

    def test_non_executable_launcher_is_rejected_before_rendering(self):
        self.binary.chmod(0o600)
        with patch.object(field_pairs, "invoke") as invoke, self.assertRaises(ValueError):
            field_pairs.benchmark(self.binary)
        invoke.assert_not_called()

    def test_portable_fixtures_and_refusal_totals(self):
        fixtures = list(field_pairs.field_pair_pages(native=False))
        self.assertEqual(len(fixtures), 8)
        for actual, existing in zip(fixtures[:5], pages(native=False), strict=True):
            self.assertEqual((actual[0], actual[1].tobytes(), actual[2]),
                             (existing[0], existing[1].tobytes(), existing[2]))
        self.assertEqual([row[3] for row in fixtures],
                         [((1, 2), (3, 4)), (), (), (), (), ((1, 2), (3, 4), (5, 6)), (), ()])

        def refuse(binary, image, vision, *, field_pairs):
            self.assertEqual((binary, vision, field_pairs), (self.binary, None, True))
            return _refusal(image), 5

        with patch.object(field_pairs, "invoke", side_effect=refuse) as invoke:
            result = field_pairs.benchmark(self.binary)
        self.assertEqual((result["protocol"], result["mode"], result["elapsed_ms"]),
                         ("synthetic-field-pairs-v1", "portable_layout_only", 40))
        self.assertEqual(result["totals"]["reasons"], {"unsplit": 8})
        self.assertEqual(result["totals"]["field_pairs"],
                         dict(reference_pairs=5, emitted_pairs=0, pair_tp=0, pair_fp=0, pair_fn=5))
        self.assertNotIn("char", result["totals"])
        serialized = json.dumps(result, allow_nan=False)
        self.assertNotIn(str(self.binary), serialized)
        for row, (key, image, refs, links), invocation in zip(
                result["pages"], fixtures, invoke.call_args_list, strict=True):
            self.assertEqual(invocation.args[1].tobytes(), image.tobytes())
            self.assertEqual((row["fixture"], row["page_sha256"], row["elapsed_ms"]),
                             (key, sha256(image.tobytes()).hexdigest(), 5))
            self.assertEqual(row["counts"]["field_pairs"]["pair_fn"], len(links))
            for ref in refs:
                self.assertNotIn(ref["text"], serialized)

    def test_native_counts_text_without_running_vision(self):
        image = Image.new("L", (48, 48), 255)
        vision = self.binary.with_name("synthetic-worker")
        worker = "a" * 64
        fixtures = [(f"fixture-{i}", image, _REFERENCE, _LINKS) for i in range(8)]
        report = _refusal(image) | _draft(*_LINKS, texts={1: "Wrong"})
        report.update(layout_status="Scanned", reason=None)
        for line in report["lines"]:
            line["attempts"] = [dict(worker_sha256=worker)]
        replies = [(report, 2)] * 7 + [(_refusal(image), 3)]
        with (patch.object(field_pairs, "field_pair_pages", return_value=fixtures) as render,
              patch.object(field_pairs, "_worker_digest", return_value=worker),
              patch.object(field_pairs, "invoke", side_effect=replies) as invoke):
            result = field_pairs.benchmark(self.binary, vision)
        render.assert_called_once_with(native=True)
        invoke.assert_called_with(self.binary, image, vision, field_pairs=True)
        self.assertEqual((result["mode"], result["worker_sha256"], result["elapsed_ms"]),
                         ("vision", worker, 17))
        self.assertEqual(result["totals"]["field_pairs"],
                         dict(reference_pairs=16, emitted_pairs=14, pair_tp=14, pair_fp=0,
                              pair_fn=2, text_exact_pairs=7))

    def test_rejects_mismatched_source_and_invalid_opt_in_schema(self):
        _, image, _, _ = next(field_pairs.field_pair_pages(native=False))
        with (patch.object(field_pairs, "invoke") as invoke,
              patch.object(field_pairs, "score_field_pairs") as score):
            for fields in (dict(page_sha256="0" * 64), dict(draft_version=2),
                           dict(field_pairs_version=True), dict(field_pairs=None)):
                invoke.return_value = (_refusal(image) | fields, 1)
                with self.subTest(fields=fields), self.assertRaises(ValueError):
                    field_pairs.benchmark(self.binary)
            score.assert_not_called()

    def test_cli_passes_paths_but_hides_them_on_failure(self):
        vision = self.binary.with_name("synthetic-worker")
        argv = [str(self.binary), "--vision", str(vision)]
        with (patch.object(field_pairs, "benchmark", return_value={"pages": []}) as run,
              redirect_stdout(StringIO()) as output):
            field_pairs.main(argv)
        self.assertEqual(json.loads(output.getvalue()), {"pages": []})
        run.assert_called_once_with(self.binary, vision)

        with (patch.object(field_pairs, "benchmark", side_effect=RuntimeError(str(vision))),
              redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as diagnostic,
              self.assertRaises(SystemExit) as failed):
            field_pairs.main(argv)
        self.assertEqual(failed.exception.code, 1)
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(diagnostic.getvalue(), "field-pairs benchmark failed\n")
