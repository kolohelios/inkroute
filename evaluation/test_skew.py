"""Deskew benchmark boundary and accounting, no external worker required."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation import page_runner, skew
from evaluation.test_pages import report_for, wire


def wrapper(image, draft):
    return dict(draft_version=2, baseline="deskew-v1", page=1, review_required=True,
                width=image.width, height=image.height, page_sha256=sha256(image.tobytes()).hexdigest(),
                source_detected=deepcopy(draft["detected"]), draft=draft,
                transform=dict(slope_per_mille=0, reason="insufficient_evidence"))


class SkewTests(unittest.TestCase):
    def test_tampered_wrapper_or_inner_report_stops_scoring(self):
        image = Image.new("L", (10, 8), 255)
        image.paste(42, (0, 0, 10, 3))
        box = [0, 0, 10, 3]
        line = dict(id="line-1", pixel_bounds=box, status="manual", action="manual", attempts=[],
                    engines=[], missing=["apple_vision"], text=None, cell=None, column=1,
                    region=dict(id="line-1", kind="print", bbox=[0, 0, 10000, 3750]),
                    detection="primary", policy="local-lines-v1", origin="detected")
        report = wrapper(image, report_for(image, layout_status="Scanned", reason=None,
                                          detected=[box], lines=[line], uncovered=[[0, 3, 10, 5]]))
        with patch.object(page_runner, "_capture", return_value=wire(report)) as capture:
            def run():
                return page_runner.invoke(Path("/fake"), image, None, deskew=True)[0]

            self.assertEqual(run(), report)
            self.assertEqual(capture.call_args.args[0],
                             ["/fake", "draft", "--allow-synthetic-draft", "--page", "1", "--deskew"])
            for field, value in (("page_sha256", "0" * 64), ("source_detected", [[0, 1, 10, 3]]),
                                 ("review_required", 1), ("draft_version", 2.0), ("extra", None),
                                 ("transform", dict(slope_per_mille=False, reason="insufficient_evidence")),
                                 ("draft", dict(report["draft"], page_sha256="0" * 64))):
                capture.return_value = wire(report | {field: value})
                with self.subTest(field=field), self.assertRaises(RuntimeError):
                    run()

    def test_paired_calls_only_change_flag_and_keep_refusals(self):
        calls = []

        def refuse(binary, image, vision, *, deskew):
            self.assertIsNone(vision)
            calls.append((sha256(image.tobytes()).digest(), deskew))
            draft = report_for(image)
            return (wrapper(image, draft) if deskew else draft), 1

        with TemporaryDirectory() as tmp, patch.object(skew, "invoke", side_effect=refuse):
            binary = Path(tmp) / "launcher"
            binary.write_bytes(b"fixture")
            report = skew.benchmark(binary)
        self.assertEqual(len(calls), 14)
        for (first, a), (second, b) in zip(calls[::2], calls[1::2], strict=True):
            self.assertEqual((first, a, b), (second, False, True))
        for counts in report["totals"].values():
            self.assertEqual(counts["geometry"]["missed"], 49)
            self.assertEqual(counts["reasons"], {"unsplit": 7})
            self.assertNotIn("char", counts)
        self.assertNotIn("lantern", json.dumps(report))
