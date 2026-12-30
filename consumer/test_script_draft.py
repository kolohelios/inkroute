"""Script draft routing with synthetic pixels and no external processes."""

import json
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import Mock, call, patch

from consumer import host
from consumer.draft import DraftPermit, _planner_bounds, draft_page
from consumer.permit import PagePermit
from consumer.test_draft import layout_reply, prepared_reply


VISION, REVCITY = host.VISION, host.REVCITY
PIN = "Ab" * 32
PRINT = dict(kind="print", reason="upright_strokes", slant=0)
CURSIVE = dict(kind="cursive_line", reason="inclined_strokes", slant=-20)
UNKNOWN = dict(kind="unknown", reason="weak_strokes", slant=None)


class ScriptDraftTests(unittest.TestCase):
    def setUp(self):
        self.boxes = [[2, 1, 8, 2], [3, 5, 9, 2], [7, 9, 6, 2]]
        self.labels = [PRINT, CURSIVE, UNKNOWN]
        self.inputs = dict(page=7, width=13, height=11, pixels=bytes(range(143)),
                           planner="/synthetic-script/plan", layout="/synthetic-script/layout",
                           recognizer="/synthetic-script/recognize", vision="/synthetic-script/vision",
                           classify_script=True, revcity="/synthetic-script/revcity", revcity_pin=PIN)
        self.parent = None
        self.mode = "script"
        self.request = None
        self.events = []
        self.ocr_status = "text"
        self.tamper_plan = False
        self.revoke_during_ocr = False

        self.classify = Mock(side_effect=self.classify_line)
        self.invoke = self.enterContext(patch("consumer.host.invoke", side_effect=self.dispatch))
        self.enterContext(patch("consumer.document._worker_digest", return_value="d" * 64))
        self.verify = self.enterContext(patch("consumer.document.verify_revcity", side_effect=self.verify_worker))

    def classify_line(self, box):
        return self.labels[self.boxes.index(box)].copy()

    def verify_worker(self, worker, pin, *, permit):
        self.assertIs(type(permit), PagePermit)
        self.assertEqual((worker, pin), (self.inputs["revcity"], PIN.lower()))
        self.events.append("verify")
        return True

    def dispatch(self, argv, data, limit, *, permit, **kwargs):
        args = self.inputs
        with permit.authorized():
            pass
        stage = argv[0]
        if stage == args["layout"]:
            self.assertIs(permit, self.parent)
            if argv[1:] == ["--script-slant-v2"]:
                # Unique sequential grayscale bytes identify each source rectangle.
                labels = []
                while data:
                    w, h = struct.unpack(">II", data[:8])
                    y, x = divmod(data[8], 13)
                    self.assertEqual(data[8:8+w*h], bytes(row * 13 + col for row in range(y, y + h)
                                                          for col in range(x, x + w)))
                    labels.append(self.classify([x, y, w, h]))
                    data = data[8+w*h:]
                return json.dumps(labels).encode()
            width, height = args["width"], args["height"]
            self.assertEqual(argv[1:], [str(width), str(height), f"--prepare-{self.mode}-v1"])
            self.assertIs(data, args["pixels"])
            self.events.append("layout")
            labels = [self.classify(box) for box in self.boxes] if self.mode == "script" else None
            reply = prepared_reply(layout_reply(width, height, self.boxes, faint=self.boxes[-1:]),
                                   width, height, mode=self.mode, labels=labels)
        elif stage == args["planner"]:
            self.assertIs(type(permit), PagePermit)
            if argv[1:] == ["--version"]:
                return host.VERSION
            self.assertEqual(argv[1:], ["plan"])
            self.events.append("plan")
            self.request = json.loads(data)
            steps = []
            for region in self.request["regions"]:
                action, required = {"print": ("recognize", [VISION]),
                                    "cursive_line": ("recognize", [REVCITY]),
                                    "mixed": ("segment", [])}[region["kind"]]
                missing = [engine for engine in required if engine not in self.request["available"]]
                steps.append(dict(region=region, action="manual" if missing else action,
                                  engines=[] if missing else required, missing=missing))
            if self.tamper_plan:
                steps[-1].update(action="compare", engines=[VISION, REVCITY])
            reply = dict(version=1, page=args["page"], policy=host.POLICY, review_required=True,
                         steps=steps)
        else:
            self.assertEqual(stage, args["recognizer"])
            self.assertIs(type(permit), PagePermit)
            self.assertTrue(kwargs["disconnect"])
            worker = argv[argv.index("--worker") + 1]
            engine = {args["vision"]: VISION, args["revcity"]: REVCITY}[worker]
            self.events.append(engine)
            if engine == REVCITY and self.revoke_during_ocr:
                self.parent.revoke()
                self.assertTrue(permit.revoked())
            status = self.ocr_status if engine == REVCITY else "text"
            reply = dict(version=1, status=status, text="synthetic" if status == "text" else None)
        return reply if isinstance(reply, bytes) else json.dumps(reply).encode()

    def draft(self, **options):
        args = self.inputs | options
        self.mode = "script" if args["classify_script"] else "print"
        self.parent = DraftPermit(**args)
        return draft_page(**args, enabled=True, permit=self.parent)

    def test_routes_each_line_once_and_keeps_layout_provenance(self):
        report = self.draft()
        self.assertEqual(report["baseline"], "script-slant-v2")
        self.assertEqual(report["detected"], self.boxes)
        self.assertEqual(self.events, ["layout", "plan", VISION, "verify", REVCITY, "verify"])
        self.assertEqual(self.request["available"], [VISION, REVCITY])
        lines = report["lines"]
        self.assertEqual([line["classification"] for line in lines], self.labels)
        self.assertEqual([line["region"]["kind"] for line in lines], ["print", "cursive_line", "mixed"])
        self.assertEqual([line["detection"] for line in lines], ["primary", "primary", "faint"])
        self.assertEqual([[a["engine"] for a in line["attempts"]] for line in lines],
                         [[VISION], [REVCITY], []])
        self.assertEqual(lines[1]["attempts"][0]["runtime_sha256"], PIN.lower())
        self.assertEqual((lines[2]["status"], lines[2]["text"]), ("manual", None))
        self.assertEqual(self.classify.call_args_list,
                         [call(box) for box in self.boxes] * 2)
        layout = self.inputs["layout"]
        self.assertEqual([inv.args[0] for inv in self.invoke.call_args_list if inv.args[0][0] == layout],
                         [[layout, "13", "11", "--prepare-script-v1"], [layout, "--script-slant-v2"]])

    def test_default_shape_and_no_classifier_call(self):
        report = self.draft(classify_script=False, revcity=None, revcity_pin=None)
        self.assertEqual(report["baseline"], "print-grid-v6")
        self.assertTrue(all("classification" not in line for line in report["lines"]))
        self.assertEqual(self.events, ["layout", "plan", VISION, VISION, VISION])
        self.classify.assert_not_called()
        self.verify.assert_not_called()

    def test_missing_workers_are_manual_without_fallback(self):
        report = self.draft(revcity=None, revcity_pin=None)
        self.assertEqual(self.events, ["layout", "plan", VISION])
        self.assertEqual([(line["status"], line["missing"], line["attempts"])
                          for line in report["lines"][1:]],
                         [("manual", [REVCITY], []), ("manual", [], [])])
        self.verify.assert_not_called()
        self.events.clear()
        print_line = self.draft(vision=None)["lines"][0]
        self.assertEqual((print_line["status"], print_line["missing"], print_line["attempts"]),
                         ("manual", [VISION], []))
        self.assertEqual(self.events, ["layout", "plan", "verify", REVCITY, "verify"])

    def test_failed_revcity_has_no_retry_or_vision_fallback(self):
        self.boxes = self.boxes[1:]
        self.labels = self.labels[1:]
        self.ocr_status = "failed"
        lines = self.draft()["lines"]
        self.assertEqual(self.events, ["layout", "plan", "verify", REVCITY, "verify"])
        attempt, = lines[0]["attempts"]
        self.assertEqual((attempt["engine"], attempt["status"], lines[0]["text"]),
                         (REVCITY, "failed", None))
        self.assertEqual(lines[1]["attempts"], [])

    def test_integrity_failure_discards_report_without_retry(self):
        checks = iter([True, False])

        def verify(*args, **kwargs):
            self.verify_worker(*args, **kwargs)
            return next(checks)

        self.verify.side_effect = verify
        self.assertIsNone(self.draft())
        self.assertEqual(self.events, ["layout", "plan", VISION, "verify", REVCITY, "verify"])

    def test_comparison_plan_is_rejected_before_ocr(self):
        self.tamper_plan = True
        self.assertIsNone(self.draft())
        self.assertEqual(self.events, ["layout", "plan"])
        self.verify.assert_not_called()

    def test_revocation_stops_postverification_and_discards_report(self):
        self.revoke_during_ocr = True
        self.assertIsNone(self.draft())
        self.assertEqual(self.events, ["layout", "plan", VISION, "verify", REVCITY])
        self.assertTrue(self.parent.revoked())
        self.assertIsNone(draft_page(**self.inputs, enabled=True, permit=self.parent))

    def test_missing_classifier_fails_closed(self):
        with patch.dict(sys.modules, {"consumer.script": None}):
            self.assertIsNone(self.draft())
        self.assertEqual(self.events, ["layout"])

    def test_invalid_configuration_never_dispatches(self):
        invalid = (dict(classify_script=False), dict(classify_script=1),
                   dict(revcity=None), dict(revcity_pin=None), dict(revcity_pin="g" * 64),
                   dict(revcity_pin="a" * 63), dict(revcity="relative"),
                   dict(revcity="/synthetic-script/../revcity"),
                   dict(revcity=Path(self.inputs["vision"])), dict(revcity=self.inputs["layout"]))
        for change in invalid:
            with self.subTest(change=change):
                self.assertIsNone(self.draft(**change))
        self.invoke.assert_not_called()

    def test_stale_claims_do_not_consume_matching_one_shot_grant(self):
        self.parent = DraftPermit(**(self.inputs | dict(revcity=Path(self.inputs["revcity"]))))
        stale = (dict(classify_script=False, revcity=None, revcity_pin=None),
                 dict(revcity=None, revcity_pin=None), dict(revcity_pin="0" * 64),
                 dict(revcity="/other/revcity"), dict(vision="/other/vision"),
                 dict(pixels=bytes(143)), dict(page=8))
        for change in stale:
            with self.subTest(change=change):
                self.assertIsNone(draft_page(**(self.inputs | change), enabled=True, permit=self.parent))
        self.invoke.assert_not_called()
        self.assertIsNotNone(draft_page(**self.inputs, enabled=True, permit=self.parent))
        self.invoke.reset_mock()
        self.assertIsNone(draft_page(**self.inputs, enabled=True, permit=self.parent))
        self.invoke.assert_not_called()

    def test_label_change_on_recomputation_stops_before_planning(self):
        self.classify.side_effect = [PRINT, CURSIVE, UNKNOWN, PRINT, PRINT, UNKNOWN]
        self.assertIsNone(self.draft())
        self.assertEqual(self.events, ["layout"])
        self.assertEqual(self.classify.call_count, 6)
        self.assertEqual(self.invoke.call_count, 2)  # Preparation plus independent recomputation.

    def test_same_kind_with_changed_label_details_stops_before_planning(self):
        for changed in ([PRINT, dict(CURSIVE, slant=-25), UNKNOWN],
                        [PRINT, CURSIVE, dict(UNKNOWN, reason="few_strokes")]):
            with self.subTest(changed=changed):
                self.events.clear()
                self.invoke.reset_mock()
                self.classify.side_effect = self.labels + changed
                self.assertIsNone(self.draft())
                self.assertEqual(self.events, ["layout"])
                self.assertEqual(self.invoke.call_count, 2)
        self.verify.assert_not_called()

    def test_classification_failure_or_revocation_blocks_planning(self):
        for prior in ([], self.labels):
            for failure in (PermissionError(), TimeoutError(), dict(PRINT, slant=True)):
                with self.subTest(recompute=bool(prior), failure=failure):
                    self.events.clear()
                    self.invoke.reset_mock()
                    self.classify.side_effect = prior + [failure, CURSIVE, UNKNOWN]
                    self.assertIsNone(self.draft())
                    self.assertEqual(self.events, ["layout"])
                    self.assertEqual(self.invoke.call_count, 1 + bool(prior))

        for revoke_on in (1, len(self.boxes) + 1):
            with self.subTest(revoke_on=revoke_on):
                self.events.clear()
                self.classify.reset_mock()

                def revoke(box):
                    if self.classify.call_count == revoke_on:
                        self.parent.revoke()
                    return self.classify_line(box)

                self.classify.side_effect = revoke
                self.assertIsNone(self.draft())
                self.assertTrue(self.parent.revoked())
                self.assertEqual(self.events, ["layout"])
        self.verify.assert_not_called()

    def test_child_recomputes_kinds_and_rejects_tampered_binding(self):
        args = self.inputs
        self.parent = parent = DraftPermit(**args)
        self.assertIsNotNone(parent._claim(**args))
        box = self.boxes[1]
        region = dict(id="line-1", kind="cursive_line", origin="detected",
                      bbox=_planner_bounds(box, 13, 11))
        review = {k: args[k] for k in ("page", "width", "height", "pixels", "planner", "recognizer",
                                      "revcity_pin")}
        review.update(regions=[region], workers={VISION: args["vision"], REVCITY: args["revcity"]},
                      classifications=[CURSIVE])
        for change in (dict(pixels=bytes(143)), dict(revcity_pin="0" * 64),
                       dict(workers={VISION: args["vision"], REVCITY: "/other/revcity"}),
                       *(dict(regions=[region | dict(kind=kind)])
                         for kind in ("print", "mixed", "unknown_line"))):
            with self.subTest(change=change):
                self.assertIsNone(parent._derive(detected=[box], **(review | change)))
        child = parent._derive(detected=[box], **review)
        self.assertIs(type(child), PagePermit)
        self.assertIsNone(parent._derive(detected=[box], **review))
        parent.revoke()
        self.assertTrue(child.revoked())
        review.pop("classifications")
        self.assertFalse(child.claim(**review))


if __name__ == "__main__":
    unittest.main()
