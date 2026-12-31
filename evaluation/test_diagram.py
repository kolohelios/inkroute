"""Diagram protocol and synthetic end-to-end acceptance."""

from copy import deepcopy
import os
from pathlib import Path
import unittest

from evaluation.diagram import _validate, fixtures, invoke, score
from evaluation.structure import invoke as structure


class DiagramTests(unittest.TestCase):
    def setUp(self):
        self.size = (200, 240)
        self.report = dict(version=1, width=200, height=240, review_required=True, truncated=False,
                           nodes=[dict(id=i, bounds=[30, y, 100, 50], ink="marked")
                                  for i, y in [(7, 10), (3, 170)]],
                           links=[dict(upper=7, lower=3, path=[[75, 79], [76, 152]],
                                       continuation="partial")], unresolved=[])

    def test_identity_is_not_order_and_unresolved_is_explicit(self):
        data = _validate(self.report, self.size)
        self.assertEqual(score(data, [(80, 195), (80, 35)], [(1, 0)])["links"], 1)
        self.assertEqual(score(data, [(80, 195), (82, 195), (80, 35)], [])['extra_links'], 1)
        data.update(links=[], unresolved=[7])
        _validate(data, self.size)

    def test_malformed_reports(self):
        for index, key, value in [
            (None, "version", True), (None, "review_required", False), (None, "truncated", 0),
            (None, "unresolved", [7]), (None, "unresolved", [3]), (None, "links", []),
            ("nodes", "id", 3), ("nodes", "id", False), ("nodes", "ink", "blank"),
            ("nodes", "bounds", [-1, 0, 20, 20]), ("nodes", "bounds", [1, 0, 400, 50]),
            ("links", "lower", 7), ("links", "lower", 9), ("links", "continuation", "certain"),
            ("links", "path", [[80, 79], [80, 78]]), ("links", "path", [[80, 70], [150, 150]]),
            ("links", "path", [[80, 40], [80, 150]]), ("links", "path", [[80, 70], [80, 170]]),
        ]:
            data = deepcopy(self.report)
            target = data if index is None else data[index][0]
            target[key] = value
            with self.subTest(index=index, key=key, value=value), self.assertRaises(ValueError):
                _validate(data, self.size)

    @unittest.skipUnless(os.environ.get("INKROUTE_STRUCTURE"), "build the Rust structure example first")
    def test_visible_links_and_negative_controls(self):
        detector = Path(os.environ["INKROUTE_STRUCTURE"])
        for key, image, centers, edges in fixtures():
            with self.subTest(key=key):
                report = invoke(detector, image)
                self.assertFalse(report["truncated"])
                base = structure(detector, image)
                self.assertEqual([(n["id"], n["bounds"]) for n in report["nodes"]],
                                 [(i, r["bounds"]) for i, r in enumerate(base["regions"], 1)
                                  if r["kind"] == "shape"])
                result = score(report, centers, edges)
                self.assertEqual((result["nodes"], result["links"]), (len(centers), len(edges)))
                self.assertEqual((result["extra_nodes"], result["extra_links"], result["partial"]), (0, 0, 0))
                if key == "converging":
                    empty, = [n for n in report["nodes"] if n["ink"] == "no_mark_detected"]
                    self.assertIn(empty["id"], [link["upper"] for link in report["links"]])
