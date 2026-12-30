"""Synthetic script reports checked without launching any OCR process."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation.script_reference import classify
from evaluation import page_runner
from evaluation.test_pages import report_for, wire

VISION, REVCITY = "apple_vision", "revcity"
PIN = "Ab" * 32


class ScriptRunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        self.binary = tmp / "inkroute"
        self.vision = tmp / "vision"
        self.revcity = tmp / "inkroute-revcity"
        self.digests = {}
        for engine, worker in ((VISION, self.vision), (REVCITY, self.revcity)):
            data = engine.encode()
            worker.write_bytes(data)
            worker.chmod(0o700)
            self.digests[engine] = sha256(data).hexdigest()
        self.capture = self.enterContext(patch.object(page_runner, "_capture"))

    def fixture(self, *, cursive_width=214, vision=True, revcity=True):
        page = Image.new("L", (2000, 200), 249)
        boxes = [[12, 7, 214, 50], [12, 65, cursive_width, 50], [12, 123, 214, 50]]
        lines, uncovered = [], []
        bottom = 0
        for i, ((x, y, w, h), kind, slope) in enumerate(zip(
                boxes, ("print", "cursive_line", "unknown"), (0, 35, None)), 1):
            uncovered.extend(([0, bottom, 2000, y - bottom], [0, y, x, h],
                              [x+w, y, 2000-x-w, h]))
            bottom = y + h
            for stem in range(1 if slope is None else 5):
                for dy in range(stem % 3, 44 - stem % 4):
                    left = 33 + 35*stem + round((slope or 0) * (dy - 22) / 100)
                    page.paste(33, (left, y + 3 + dy, left + 3, y + 4 + dy))
            label = classify(page.tobytes(), page.width, boxes[i-1])
            self.assertEqual(label["kind"], kind)
            key = f"line-{i}"
            line = dict(id=key, region=dict(id=key, kind="mixed" if slope is None else kind,
                                           bbox=[5*x, 50*y, 5*w, 50*h]),
                        pixel_bounds=boxes[i-1], column=1, cell=None, detection="primary",
                        policy="local-lines-v1", origin="detected", classification=label,
                        action="segment", engines=[], missing=[], status="manual", text=None, attempts=[])
            if slope is not None:
                engine = VISION if kind == "print" else REVCITY
                configured = vision if engine == VISION else revcity
                if configured:
                    crop = Image.new("L", (w + 24, h + 24), 255)
                    crop.paste(page.crop((x, y, x+w, y+h)), (12, 12))
                    blocked = engine == REVCITY and w + 24 > 16 * (h + 24)
                    status, text = ("unavailable", None) if blocked else ("text", "synthetic")
                    line.update(action="recognize", engines=[engine], status=status, text=text,
                                padding=12, crop_sha256=sha256(crop.tobytes()).hexdigest(),
                                attempts=[dict(engine=engine, status=status, text=text,
                                               worker_sha256=self.digests[engine],
                                               runtime_sha256=PIN.lower() if engine == REVCITY and not blocked
                                               else None)])
                else:
                    line.update(action="manual", missing=[engine])
            lines.append(line)
        uncovered.append([0, bottom, 2000, 200 - bottom])
        report = report_for(page, layout_status="Scanned", detected=boxes, uncovered=uncovered,
                            reason=None, lines=lines)
        return page, dict(report, baseline="script-slant-v2")

    def invoke(self, page, report, *, vision=True, revcity=True):
        self.capture.return_value = wire(report)
        validated, _ = page_runner.invoke(self.binary, page, self.vision if vision else None,
                                          classify_script=True, revcity=self.revcity if revcity else None,
                                          revcity_pin=PIN if revcity else None)
        self.assertEqual(validated, report)

    def test_routes_and_classifies_original_boxes(self):
        page, report = self.fixture()
        with patch("evaluation.script_reference.classify", wraps=classify) as classify_line:
            self.invoke(page, report)
        self.assertEqual([call.args for call in classify_line.call_args_list],
                         [(page.tobytes(), page.width, box) for box in report["detected"]])
        self.assertEqual(self.capture.call_args.args[0], [str(self.binary), "draft", "--allow-synthetic-draft",
                         "--page", "1", "--vision-worker", str(self.vision), "--classify-script",
                         "--revcity-worker", str(self.revcity), "--revcity-pin", PIN])
        unknown = report["lines"][2]
        self.assertEqual((unknown["action"], unknown["status"], unknown["attempts"]), ("segment", "manual", []))
        unknown.update(action="recognize", engines=[VISION], attempts=report["lines"][0]["attempts"])
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(page, report)

    def test_rejects_changed_or_missing_classification_and_integrity_fields(self):
        page, report = self.fixture()
        for field, value in (("classification", None), ("classification.kind", "print"),
                             ("classification.reason", "upright_strokes"), ("classification.slant", 0),
                             ("attempt.worker_sha256", self.digests[VISION]),
                             ("attempt.runtime_sha256", "0" * 64), ("attempt.runtime_sha256", None),
                             ("crop_sha256", "0" * 64), ("padding", 12.0), ("extra", True)):
            with self.subTest(field=field, value=value), self.assertRaisesRegex(RuntimeError, "draft failed"):
                invalid = deepcopy(report)
                line = invalid["lines"][1]
                if field == "classification":
                    del line[field]
                elif field.startswith("classification."):
                    line["classification"][field.split(".")[1]] = value
                elif field.startswith("attempt."):
                    line["attempts"][0][field.split(".")[1]] = value
                else:
                    line[field] = value
                self.invoke(page, invalid)

    def test_missing_workers_are_manual_without_fallback(self):
        page, report = self.fixture(vision=False, revcity=False)
        self.invoke(page, report, vision=False, revcity=False)
        self.assertEqual(self.capture.call_args.args[0][-1:], ["--classify-script"])
        self.assertEqual([line["missing"] for line in report["lines"]], [[VISION], [REVCITY], []])
        report["lines"][1]["missing"] = [VISION]
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(page, report, vision=False, revcity=False)

    def test_revcity_unavailable_before_dispatch_and_at_worker(self):
        # With padding, width 1160 is exactly 16:1; width 1161 must not dispatch.
        for width, accepts_pin in ((1160, True), (1161, False)):
            with self.subTest(width=width):
                page, report = self.fixture(cursive_width=width)
                line = report["lines"][1]
                attempt = line["attempts"][0]
                line.update(status="unavailable", text=None)
                attempt.update(status="unavailable", text=None, runtime_sha256=None)
                self.invoke(page, report)
                attempt["worker_sha256"] = self.digests[VISION]
                with self.assertRaisesRegex(RuntimeError, "draft failed"):
                    self.invoke(page, report)
                attempt.update(worker_sha256=self.digests[REVCITY], runtime_sha256=PIN.lower())
                if accepts_pin:
                    self.invoke(page, report)
                else:
                    with self.assertRaisesRegex(RuntimeError, "draft failed"):
                        self.invoke(page, report)

    def test_default_keeps_print_schema_without_classifying(self):
        page, report = self.fixture(vision=False, revcity=False)
        report["baseline"] = "print-grid-v6"
        for line in report["lines"]:
            del line["classification"]
            line["region"]["kind"] = "print"
            line.update(action="manual", missing=[VISION])
        self.capture.return_value = wire(report)
        with patch("evaluation.script_reference.classify") as classify_line:
            self.assertEqual(page_runner.invoke(self.binary, page, None)[0], report)
            report["lines"][0]["classification"] = dict(kind="print", reason="upright_strokes", slant=0)
            self.capture.return_value = wire(report)
            with self.assertRaisesRegex(RuntimeError, "draft failed"):
                page_runner.invoke(self.binary, page, None)
            classify_line.assert_not_called()

    def test_invalid_options_do_not_launch(self):
        page = Image.new("L", (10, 10), 255)
        for options in (dict(revcity=self.revcity, revcity_pin=PIN),
                        dict(classify_script=1), dict(classify_script=True, revcity=self.revcity),
                        dict(classify_script=True, revcity_pin=PIN),
                        dict(classify_script=True, revcity=self.revcity, revcity_pin="g" * 64)):
            with self.subTest(options=options), self.assertRaisesRegex(RuntimeError, "draft failed"):
                page_runner.invoke(self.binary, page, None, **options)
        self.capture.assert_not_called()
