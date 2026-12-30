"""Paragraph benchmark accounting, with no launcher or Vision process required."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

from PIL import Image

from evaluation import paragraphs
from evaluation.paragraph_fixtures import paragraph_pages


_LAYOUT_KEYS = {"pages", "geometry", "cell_localization_proxy", "cell_structure",
                "layout_statuses", "layout_failures", "attempt_blocked_pages", "reasons", "statuses"}


def _refusal(image):
    return dict(draft_version=1, paragraphs_version=1, baseline="print-grid-v6",
                page=1, width=image.width, height=image.height, review_required=True,
                page_sha256=sha256(image.tobytes()).hexdigest(),
                layout_status="Unsplit", reason="unsplit", lines=[], detected=[], paragraphs=[],
                uncovered=[[0, 0, *image.size]], faint=[], gutter=None, grid=None)


class ParagraphBenchmarkTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.binary = Path(tmp) / "synthetic-launcher"
        self.binary.write_bytes(b"launcher")

    def test_portable_fixture_dispatch_and_refusal_counts(self):
        expected = list(paragraph_pages(native=False))

        def refuse(binary, image, vision, *, paragraphs):
            self.assertEqual((binary, vision, paragraphs), (self.binary, None, True))
            return _refusal(image), 5

        with patch.object(paragraphs, "invoke", side_effect=refuse) as invoke:
            result = paragraphs.benchmark(self.binary)

        self.assertEqual(invoke.call_count, 3)
        self.assertEqual((result["protocol"], result["split"], result["mode"], result["elapsed_ms"]),
                         ("synthetic-paragraphs-v1", "development", "portable_layout_only", 15))
        self.assertEqual((result["draft_version"], result["paragraphs_version"], result["baseline"]),
                         (1, 1, "print-grid-v6"))
        self.assertEqual(result["launcher_sha256"], sha256(b"launcher").hexdigest())
        self.assertIsNone(result["worker_sha256"])
        totals = result["totals"]
        self.assertEqual(set(totals), _LAYOUT_KEYS | {"paragraphs"})
        self.assertEqual(totals["reasons"], {"unsplit": 3})
        self.assertEqual(totals["geometry"]["missed"], 28)
        self.assertEqual(totals["paragraphs"], dict(reference_groups=12, emitted_groups=0,
                         exact_groups=0, join_tp=0, join_fp=0, join_fn=16))
        serialized = json.dumps(result, allow_nan=False)
        self.assertNotIn(str(self.binary), serialized)
        for row, (key, image, refs), invocation in zip(
                result["pages"], expected, invoke.call_args_list, strict=True):
            digest = sha256(image.tobytes()).hexdigest()
            self.assertEqual(sha256(invocation.args[1].tobytes()).hexdigest(), digest)
            self.assertEqual((row["fixture"], row["page_sha256"], row["elapsed_ms"]), (key, digest, 5))
            counts = row["counts"]
            self.assertEqual(set(counts), _LAYOUT_KEYS | {"paragraphs"})
            self.assertEqual(set(counts["paragraphs"]), set(totals["paragraphs"]))
            self.assertEqual(counts["cell_structure"], dict(total=0, correct=0, spurious=0))
            self.assertEqual(counts["geometry"]["missed"], len(refs))
            for slot in refs:
                self.assertNotIn(slot["text"], serialized)

    def test_vision_counts_exact_groups_and_text_separately_from_refusals(self):
        vision = self.binary.with_name("synthetic-worker")
        vision.write_bytes(b"worker")
        vision.chmod(0o700)
        digest = sha256(b"worker").hexdigest()
        boxes = [[3, 4, 20, 6], [3, 14, 20, 6]]
        image = Image.new("L", (32, 32), 255)
        reference = [dict(box=box, text=text, style="print", field="other", cell=None, paragraph=1)
                     for box, text in zip(boxes, ("synthetic truth", "second slot"), strict=True)]

        def scanned(first_text):
            lines = [dict(id=f"line-{i}", pixel_bounds=box, status="text", text=text, cell=None,
                          attempts=[dict(worker_sha256=digest, status="text", text=text)])
                     for i, (box, text) in enumerate(zip(boxes, (first_text, "second slot")), 1)]
            group = dict(line_ids=["line-1", "line-2"], text=f"{first_text} second slot")
            return dict(_refusal(image), layout_status="Scanned", reason=None, detected=boxes,
                        lines=lines, paragraphs=[group])

        fixtures = [(f"example-{i}", image, reference) for i in range(3)]
        replies = [(scanned("synthetic truth"), 7), (scanned("synthetic candidate"), 3),
                   (_refusal(image), 2)]
        with (patch.object(paragraphs, "paragraph_pages", return_value=fixtures) as render,
              patch.object(paragraphs, "invoke", side_effect=replies) as invoke):
            result = paragraphs.benchmark(self.binary, vision)
        render.assert_called_once_with(native=True)
        self.assertEqual(invoke.call_args_list, [call(self.binary, image, vision, paragraphs=True)] * 3)
        self.assertEqual((result["mode"], result["worker_sha256"], result["elapsed_ms"]),
                         ("vision", digest, 12))
        totals = result["totals"]
        self.assertEqual(totals["reasons"], {"unsplit": 1})
        self.assertEqual(totals["geometry"]["matches"], 4)
        self.assertEqual(totals["geometry"]["missed"], 2)
        self.assertIn("char", totals)
        self.assertEqual(totals["paragraphs"], dict(reference_groups=3, emitted_groups=2,
                         exact_groups=2, text_exact_groups=1, join_tp=2, join_fp=0, join_fn=1))
        self.assertEqual([row["counts"]["paragraphs"]["text_exact_groups"] for row in result["pages"]],
                         [1, 0, 0])
        serialized = json.dumps(result, allow_nan=False)
        for secret in (str(vision), "synthetic truth", "synthetic candidate", "second slot"):
            self.assertNotIn(secret, serialized)

    def test_wrong_source_or_paragraph_version_is_not_scored(self):
        _, image, _ = next(paragraph_pages())
        report = _refusal(image)
        with (patch.object(paragraphs, "invoke") as invoke,
              patch.object(paragraphs, "score_page") as score):
            for fields in (dict(page_sha256="0" * 64), dict(draft_version=2),
                           dict(paragraphs_version=True), dict(paragraphs=None)):
                invoke.return_value = (report | fields, 1)
                with self.subTest(fields=fields), self.assertRaises(ValueError):
                    paragraphs.benchmark(self.binary)
            score.assert_not_called()

    def test_cli_arguments_and_failures_do_not_disclose_paths(self):
        argv = [str(self.binary), "--vision", "/synthetic/worker"]
        with (patch.object(paragraphs, "benchmark", return_value={"pages": []}) as run,
              redirect_stdout(StringIO()) as output):
            paragraphs.main(argv)
        self.assertEqual(json.loads(output.getvalue()), {"pages": []})
        run.assert_called_once_with(self.binary, Path(argv[2]))

        for args in (argv, argv + ["/synthetic/not-a-document-input"]):
            with (patch.object(paragraphs, "benchmark", side_effect=RuntimeError(str(self.binary))),
                  redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as diagnostic,
                  self.assertRaises(SystemExit)):
                paragraphs.main(args)
            self.assertEqual(output.getvalue(), "")
            self.assertNotIn(str(self.binary), diagnostic.getvalue())
            self.assertNotIn("/synthetic/", diagnostic.getvalue())
