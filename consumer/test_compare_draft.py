"""Paired drafts through the reviewed host, using only synthetic replies."""

from hashlib import sha256
import json
import os
import unittest
from unittest.mock import patch

from consumer import host
from consumer.draft import DraftPermit, _planner_bounds, draft_page
from consumer.permit import PADDING, PagePermit
from consumer.test_draft import layout_reply, prepared_reply


VISION, REVCITY = host.VISION, host.REVCITY
PIN = "Ab" * 32


@unittest.skipUnless(os.environ.get("INKROUTE_PREPARE_BIN"), "run via evaluation/document.sh")
class NativeCompareTests(unittest.TestCase):
    def test_prepared_regions_reach_the_real_planner_without_selecting_text(self):
        pixels = bytearray([255]) * (103 * 61)
        boxes = [[7, 3, 49, 5], [10, 30, 57, 7]]
        for x, y, w, h in boxes:
            for row in range(y, y + h):
                start = row * 103 + x
                pixels[start:start + w] = bytes(w)
        args = dict(page=1, width=103, height=61, pixels=bytes(pixels),
                    planner=os.environ["INKROUTE_PLANNER_BIN"], layout=os.environ["INKROUTE_PREPARE_BIN"],
                    recognizer="/synthetic/recognizer", vision="/synthetic/vision",
                    revcity="/synthetic/revcity", revcity_pin=PIN, compare_lines=True)
        with (patch("consumer.document._worker_digest", return_value="a" * 64),
              patch("consumer.document.verify_revcity", return_value=True) as verify,
              patch("consumer.document._recognize", return_value=("text", "same")) as recognize):
            report = draft_page(**args, enabled=True, permit=DraftPermit(**args))
        self.assertEqual(report["detected"], boxes)
        self.assertEqual([call.args[1] for call in recognize.call_args_list],
                         [args["vision"], args["revcity"]] * 2)
        self.assertEqual(verify.call_count, 4)
        self.assertEqual(len(report["lines"]), 2)
        for line in report["lines"]:
            self.assertEqual((line["region"]["kind"], line["status"], line["text"]),
                             ("unknown_line", "comparison", None))
            self.assertEqual([a["engine"] for a in line["attempts"]], [VISION, REVCITY])


class CompareDraftTests(unittest.TestCase):
    def setUp(self):
        self.args = dict(page=7, width=13, height=35, pixels=bytes(455),
                         planner="/synthetic/plan", layout="/synthetic/layout",
                         recognizer="/synthetic/recognize", vision="/synthetic/vision",
                         revcity="/synthetic/revcity", revcity_pin=PIN, compare_lines=True)
        self.workers = {VISION: self.args["vision"], REVCITY: self.args["revcity"]}
        self.digests = dict(zip(self.workers.values(), ("a" * 64, "b" * 64)))
        self.events = []
        self.boxes = [[2, 1, 8, 2], [3, 5, 9, 2]]
        self.ocr = {engine: dict(version=1, status="text", text="same") for engine in self.workers}
        self.plan_change = {}
        self.revoke_on = None
        self.enterContext(patch("consumer.draft_permit._classify_lines", side_effect=AssertionError))
        self.enterContext(patch("consumer.document._worker_digest", side_effect=self.digests.get))
        self.invoke = self.enterContext(patch("consumer.host.invoke", side_effect=self.dispatch))
        self.verify = self.enterContext(patch("consumer.document.verify_revcity", return_value=True))

    def dispatch(self, argv, data, limit, *, permit, **kwargs):
        with permit.authorized():
            pass
        args = self.args
        if argv[0] == args["layout"]:
            self.assertIs(permit, self.parent)
            width, height = args["width"], args["height"]
            self.assertEqual(argv[1:], [str(width), str(height), "--prepare-compare-v1"])
            self.assertIs(data, args["pixels"])
            self.events.append("layout")
            reply = prepared_reply(layout_reply(width, height, self.boxes, faint=self.boxes[-1:]),
                                   width, height, mode="compare")
        elif argv[0] == args["planner"]:
            self.assertIs(type(permit), PagePermit)
            if argv[1:] == ["--version"]:
                self.events.append("version")
                return host.VERSION
            self.assertEqual(argv[1:], ["plan"])
            self.events.append("plan")
            request = json.loads(data)
            self.assertEqual(request, dict(version=1, page=7, available=[VISION, REVCITY],
                                           regions=[dict(id=f"line-{i}", kind="unknown_line",
                                                         bbox=_planner_bounds(box, 13, 35))
                                                    for i, box in enumerate(self.boxes, 1)]))
            steps = [dict(region=region, action="compare", engines=[VISION, REVCITY], missing=[])
                     for region in request["regions"]]
            steps[-1].update(self.plan_change)
            reply = dict(version=1, page=7, policy=host.POLICY, review_required=True, steps=steps)
        else:
            self.assertEqual(argv[0], args["recognizer"])
            self.assertTrue(kwargs["disconnect"])
            worker = argv[argv.index("--worker") + 1]
            engine = next(engine for engine, path in self.workers.items() if path == worker)
            self.events.append(engine)
            if engine == self.revoke_on:
                self.parent.revoke()
                self.assertTrue(permit.revoked())
            reply = self.ocr[engine]
        return reply if isinstance(reply, bytes) else json.dumps(reply).encode()

    def draft(self, **changes):
        args = self.args | changes
        self.parent = DraftPermit(**args)
        return draft_page(**args, enabled=True, permit=self.parent)

    def test_matching_attempts_keep_full_provenance_but_do_not_supply_text(self):
        report = self.draft()
        self.assertEqual(self.events, ["layout", "version", "plan", VISION, REVCITY, VISION, REVCITY])
        self.assertEqual((report["baseline"], report["layout_status"], report["reason"]),
                         ("compare-lines-v2", "Scanned", None))
        self.assertEqual(report["detected"], self.boxes)
        self.assertEqual(report["uncovered"], layout_reply(13, 35, self.boxes)["uncovered"])
        self.assertEqual(report["faint"], self.boxes[-1:])
        for i, (box, line) in enumerate(zip(self.boxes, report["lines"], strict=True), 1):
            self.assertEqual((line["action"], line["status"], line["text"]),
                             ("compare", "comparison", None))
            self.assertFalse({"classification", "label"} & line.keys())
            self.assertEqual((line["pixel_bounds"], line["column"], line["cell"]), (box, 1, None))
            self.assertEqual(line["detection"], "primary" if i == 1 else "faint")
            _, _, w, h = box
            side = b"\xff" * PADDING
            border = b"\xff" * ((w + 2 * PADDING) * PADDING)
            crop = border + (side + bytes(w) + side) * h + border
            self.assertEqual((line["padding"], line["crop_sha256"]), (PADDING, sha256(crop).hexdigest()))
            self.assertEqual(line["attempts"], [
                dict(engine=VISION, status="text", text="same", worker_sha256="a" * 64, runtime_sha256=None),
                dict(engine=REVCITY, status="text", text="same", worker_sha256="b" * 64,
                     runtime_sha256=PIN.lower()),
            ])
        self.assertEqual(self.verify.call_count, 4)

    def test_unavailable_and_failed_attempts_do_not_change_action_or_retry(self):
        self.boxes = self.boxes[:1]
        self.digests[self.workers[VISION]] = None
        for status in ("text", "failed", "malformed"):
            with self.subTest(status=status):
                self.events.clear()
                self.ocr[REVCITY] = dict(version=1, status="failed" if status == "malformed" else status,
                                         text=None if status == "failed" else "same")
                line, = self.draft()["lines"]
                self.assertEqual(self.events, ["layout", "version", "plan", REVCITY])
                self.assertEqual((line["action"], line["status"], line["text"]),
                                 ("compare", "comparison", None))
                self.assertEqual(line["attempts"], [
                    dict(engine=VISION, status="unavailable", text=None,
                         worker_sha256=None, runtime_sha256=None),
                    dict(engine=REVCITY, status=status, text="same" if status == "text" else None,
                         worker_sha256="b" * 64, runtime_sha256=PIN.lower()),
                ])

    def test_malformed_plan_stops_before_ocr(self):
        self.plan_change.update(engines=[REVCITY, VISION])
        self.assertIsNone(self.draft())
        self.assertEqual(self.events, ["layout", "version", "plan"])
        self.verify.assert_not_called()

    def test_failed_attempt_with_bad_postverification_discards_the_page(self):
        self.ocr[REVCITY] = dict(version=1, status="failed", text=None)
        self.verify.side_effect = [True, False]
        self.assertIsNone(self.draft())
        self.assertEqual(self.events, ["layout", "version", "plan", VISION, REVCITY])
        self.assertEqual(self.verify.call_count, 2)

    def test_revocation_during_attempt_discards_page_and_stops_postverification(self):
        self.revoke_on = REVCITY
        self.assertIsNone(self.draft())
        self.assertEqual(self.events, ["layout", "version", "plan", VISION, REVCITY])
        self.verify.assert_called_once()
        self.assertIsNone(draft_page(**self.args, enabled=True, permit=self.parent))

    def test_16_lines_get_pairs_and_17_keep_layout_without_planning(self):
        self.boxes = [[2, 2 * i, 8, 1] for i in range(16)]
        self.assertEqual(len(self.draft()["lines"]), 16)
        self.assertEqual(self.events, ["layout", "version", "plan"] + [VISION, REVCITY] * 16)
        self.events.clear()
        self.boxes.append([2, 32, 8, 1])
        report = self.draft()
        self.assertEqual(self.events, ["layout"])
        self.assertEqual((report["reason"], report["layout_status"], report["lines"]),
                         ("attempt_limit", "Scanned", []))
        self.assertEqual(report["detected"], self.boxes)
        self.assertEqual(report["uncovered"], layout_reply(13, 35, self.boxes)["uncovered"])
        self.assertEqual(report["faint"], self.boxes[-1:])

    def test_invalid_configs_and_stale_claims_never_dispatch(self):
        self.parent = DraftPermit(**self.args)
        invalid = (dict(compare_lines=1), dict(classify_script=True), dict(vision=None),
                   dict(revcity=None), dict(revcity_pin=None), dict(revcity_pin="g" * 64),
                   dict(vision="relative"), dict(revcity=self.args["vision"]))
        stale = (dict(compare_lines=False, classify_script=True), dict(revcity_pin="0" * 64),
                 dict(vision="/other/vision"), dict(revcity="/other/revcity"), dict(page=8))
        for change in invalid + stale:
            with self.subTest(change=change):
                args = self.args | change
                self.assertIsNone(draft_page(**args, enabled=True, permit=self.parent))
                if change in invalid:
                    self.assertIsNone(DraftPermit(**args)._claim(**args))
        self.invoke.assert_not_called()
        self.assertIsNotNone(draft_page(**self.args, enabled=True, permit=self.parent))

    def test_child_binds_every_kind_and_shares_parent_revocation(self):
        parent = DraftPermit(**self.args)
        self.assertIsNotNone(parent._claim(**self.args))
        review = {k: self.args[k] for k in ("page", "width", "height", "pixels", "planner",
                                           "recognizer", "revcity_pin")}
        regions = [dict(id=f"line-{i}", kind="unknown_line", origin="detected",
                        bbox=_planner_bounds(box, 13, 35)) for i, box in enumerate(self.boxes, 1)]
        review.update(regions=regions, workers=self.workers)
        for kind in host.RULES.keys() - {"unknown_line"}:
            with self.subTest(kind=kind):
                bad = review | dict(regions=[regions[0], regions[1] | dict(kind=kind)])
                self.assertIsNone(parent._derive(detected=self.boxes, **bad))
        child = parent._derive(detected=self.boxes, **review)
        self.assertIs(type(child), PagePermit)
        parent.revoke()
        self.assertTrue(child.revoked())
        self.assertFalse(child.claim(**review))
