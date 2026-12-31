"""Synthetic comparison reports checked without running either OCR worker."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation import page_runner
from evaluation.test_pages import report_for, wire

VISION, REVCITY = "apple_vision", "revcity"
PIN = "Ab" * 32


class CompareRunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        self.binary = tmp / "inkroute"
        self.vision, self.revcity = tmp / "vision", tmp / "inkroute-revcity"
        self.digests = {}
        for engine, worker in ((VISION, self.vision), (REVCITY, self.revcity)):
            data = engine.encode()
            worker.write_bytes(data)
            worker.chmod(0o700)
            self.digests[engine] = sha256(data).hexdigest()
        self.capture = self.enterContext(patch.object(page_runner, "_capture"))

    def fixture(self, *, count=1, w=80):
        page = Image.new("L", (500, 100), 249)
        boxes, uncovered, lines = [], [], []
        x, h, bottom = 5, 2, 0
        for i in range(count):
            y = 4 + 4*i
            box = [x, y, w, h]
            boxes.append(box)
            uncovered.extend(([0, bottom, 500, y - bottom], [0, y, x, h],
                              [x+w, y, 500-x-w, h]))
            bottom = y + h
            page.paste(160, (x + 1, y, x + 3, y + h))
            crop = Image.new("L", (w + 24, h + 24), 255)
            crop.paste(page.crop((x, y, x+w, y+h)), (12, 12))
            key = f"line-{i + 1}"
            attempts = [dict(engine=engine, status="text", text="synthetic",
                             worker_sha256=self.digests[engine],
                             runtime_sha256=PIN.lower() if engine == REVCITY else None)
                        for engine in (VISION, REVCITY)]
            if w > 392:  # (392 + 24) / (2 + 24) == 16
                attempts[1].update(status="unavailable", text=None, runtime_sha256=None)
            lines.append(dict(id=key, region=dict(id=key, kind="unknown_line",
                                                   bbox=[20*x, 100*y, 20*w, 100*h]),
                              pixel_bounds=box, column=1, cell=None, detection="faint",
                              policy="local-lines-v1", origin="detected", action="compare",
                              engines=[VISION, REVCITY], missing=[], status="comparison", text=None,
                              padding=12, crop_sha256=sha256(crop.tobytes()).hexdigest(), attempts=attempts))
        uncovered.append([0, bottom, 500, 100 - bottom])
        reason = "attempt_limit" if count > 16 else None
        report = report_for(page, layout_status="Scanned", detected=boxes, faint=boxes,
                            uncovered=uncovered, reason=reason, lines=[] if reason else lines)
        return page, dict(report, baseline="compare-lines-v2")

    def invoke(self, page, report, *, evidence=False):
        self.capture.return_value = wire(report)
        validated, _ = page_runner.invoke(self.binary, page, self.vision, compare_lines=True,
                                          revcity=self.revcity, revcity_pin=PIN, revcity_evidence=evidence)
        self.assertEqual(validated, report)

    def test_evidence_belongs_only_to_the_matching_revcity_attempt(self):
        page, report = self.fixture(count=2)
        frozen = json.loads(Path(__file__).with_name("alternatives.json").read_text())
        report["revcity_evidence_version"] = 1
        vision, rev = report["lines"][0]["attempts"]
        rev.update(text=frozen["text"], alternatives=dict(frozen["alternatives"], calibrated=False))
        report["lines"][1]["attempts"][1]["alternatives"] = None
        self.invoke(page, report, evidence=True)
        self.assertIn("--revcity-evidence", self.capture.call_args.args[0])
        with self.assertRaises(RuntimeError):
            self.invoke(page, report)
        for target, key, value in ((vision, "alternatives", None), (rev, "text", "wrong"),
                                   (report, "revcity_evidence_version", True)):
            with patch.dict(target, {key: value}), self.assertRaises(RuntimeError):
                self.invoke(page, report, evidence=True)
        del rev["alternatives"]
        with self.assertRaises(RuntimeError):
            self.invoke(page, report, evidence=True)

    def test_agreement_and_disagreement_stay_review_only(self):
        page, report = self.fixture()
        with patch("evaluation.script_reference.classify") as classify_line:
            self.invoke(page, report)
            report["lines"][0]["attempts"][1]["text"] = "different"
            self.invoke(page, report)
        classify_line.assert_not_called()
        self.assertEqual(self.capture.call_args.args[0], [str(self.binary), "draft", "--allow-synthetic-draft",
                         "--page", "1", "--vision-worker", str(self.vision), "--compare-lines",
                         "--revcity-worker", str(self.revcity), "--revcity-pin", PIN])

    def test_rejects_tampered_lines_and_attempts(self):
        page, report = self.fixture()
        attempts = report["lines"][0]["attempts"]
        for field, value in (("baseline", "print-grid-v6"), ("engines", [REVCITY, VISION]),
                             ("attempts", attempts[::-1]), ("attempts", attempts[:1]),
                             ("attempts", attempts[:1] * 2), ("status", "text"),
                             ("text", "synthetic"), ("classification", None),
                             ("region", dict(report["lines"][0]["region"], kind="print")),
                             ("action", "recognize"), ("missing", [REVCITY]),
                             ("crop_sha256", "0" * 64), ("padding", 12.0),
                             ("vision.runtime_sha256", PIN.lower()), ("vision.text", ""),
                             ("revcity.worker_sha256", self.digests[VISION]),
                             ("revcity.runtime_sha256", PIN), ("revcity.runtime_sha256", None),
                             ("revcity.status", "comparison"), ("revcity.extra", None)):
            with self.subTest(field=field, value=value), self.assertRaisesRegex(RuntimeError, "draft failed"):
                invalid = deepcopy(report)
                line = invalid["lines"][0]
                if field == "baseline":
                    invalid[field] = value
                elif "." in field:
                    engine, key = field.split(".")
                    line["attempts"][int(engine == "revcity")][key] = value
                else:
                    line[field] = value
                self.invoke(page, invalid)

    def test_failure_does_not_promote_the_other_candidate(self):
        page, report = self.fixture()
        for i in (0, 1):
            with self.subTest(engine=i):
                failed = deepcopy(report)
                line = failed["lines"][0]
                line["attempts"][i].update(status="failed", text=None)
                self.invoke(page, failed)
                line["attempts"][i]["text"] = "partial"
                with self.assertRaisesRegex(RuntimeError, "draft failed"):
                    self.invoke(page, failed)
                line["attempts"][i]["text"] = None
                line.update(status="text", text="synthetic")
                with self.assertRaisesRegex(RuntimeError, "draft failed"):
                    self.invoke(page, failed)

    def test_unavailable_before_dispatch_and_at_worker(self):
        for width in (392, 393):
            with self.subTest(width=width):
                page, report = self.fixture(w=width)
                attempt = report["lines"][0]["attempts"][1]
                attempt.update(status="unavailable", text=None, runtime_sha256=None)
                self.invoke(page, report)
                attempt["runtime_sha256"] = PIN.lower()
                if width == 392:
                    self.invoke(page, report)
                else:
                    with self.assertRaisesRegex(RuntimeError, "draft failed"):
                        self.invoke(page, report)
                    attempt.update(status="failed", runtime_sha256=None)
                    with self.assertRaisesRegex(RuntimeError, "draft failed"):
                        self.invoke(page, report)

    def test_attempt_and_crop_limits(self):
        page, report = self.fixture(count=16)
        self.invoke(page, report)
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(page, dict(report, reason="attempt_limit", lines=[]))
        page, capped = self.fixture(count=17)
        self.invoke(page, capped)
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(page, dict(capped, reason=None))
        page = Image.new("L", (2048, 2048), 249)
        crop_limited = report_for(page, layout_status="Scanned", detected=[[0, 0, 2048, 2047]],
                                  uncovered=[[0, 2047, 2048, 1]], reason="crop_limit")
        self.invoke(page, dict(crop_limited, baseline="compare-lines-v2"))

    def test_invalid_options_do_not_launch(self):
        page, _ = self.fixture()
        valid = dict(compare_lines=True, revcity=self.revcity, revcity_pin=PIN)
        for vision, override in ((None, {}), (self.vision, dict(revcity=None)),
                                 (self.vision, dict(revcity=str(self.revcity))),
                                 (self.vision, dict(revcity_pin=None)),
                                 (self.vision, dict(revcity_pin="g" * 64)),
                                 (self.vision, dict(classify_script=True)),
                                 (self.vision, dict(compare_lines=1))):
            with (self.subTest(vision=vision, override=override),
                  self.assertRaisesRegex(RuntimeError, "draft failed")):
                page_runner.invoke(self.binary, page, vision, **(valid | override))
        self.capture.assert_not_called()

    def test_layout_only_report_still_requires_comparison_configuration(self):
        page, _ = self.fixture()
        raw = wire(dict(report_for(page), baseline="compare-lines-v2"))
        valid = dict(compare_lines=True, revcity_digest=self.digests[REVCITY], revcity_pin=PIN)
        for configured, digest, override in ((False, self.digests[VISION], {}), (True, None, {}),
                                             (True, self.digests[VISION], dict(revcity_digest=None)),
                                             (True, self.digests[VISION], dict(revcity_pin=None)),
                                             (True, self.digests[VISION], dict(classify_script=True))):
            with self.subTest(configured=configured, digest=digest, override=override):
                with self.assertRaisesRegex(ValueError, "invalid draft"):
                    page_runner._validate(raw, page, page.tobytes(), configured, digest, **(valid | override))
