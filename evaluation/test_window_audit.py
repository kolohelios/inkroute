"""Network-free checks of the local source-window diagnostic."""

from copy import deepcopy
import unittest

from evaluation.window_audit import audit


class WindowAuditTests(unittest.TestCase):
    def setUp(self):
        self.text = "Several parcels reached London"
        self.cloud = "Several parcels reached London!"
        self.items = [dict(id=1, role="band", status="candidate", bounds=[0, 0, 400, 200],
                           attempts=[dict(text=self.text)]),
                      dict(id=2, role="writing", status="candidate", bounds=[0, 10, 300, 25])]
        self.refs = [dict(text=self.text, coords=[[0, 10], [299, 34]]),
                     dict(text="Yellow autumn leaves on the road", coords=[[0, 80], [299, 104]])]
        self.before = dict(policy="band-lines-v2", status="ready", bands=[dict(item_id=1, lines=[
            dict(local_line=1, cloud_line=1, status="different", basis="spelling")])])
        self.after = deepcopy(self.before)
        self.after.update(source_policy="local-window-v1", source_status="checked")
        self.row = self.after["bands"][0]["lines"][0]
        self.row["source_item_id"] = 2

    def score(self):
        return audit(self.items, self.cloud, self.before, self.after, self.refs)

    def test_geometry_and_reference_text_are_separate_requirements(self):
        self.assertEqual(self.score(), dict(differences=1, linked=1, agree=1,
                                            without_window=0, spelling=1))
        self.cloud = "Unknown"
        self.assertEqual(self.score()["inconclusive"], 1)
        self.cloud = self.refs[1]["text"]
        self.assertEqual(self.score()["conflict"], 1)
        # A better, unlinked proposal should win the box assignment.
        self.items.append(self.items[1] | dict(id=3, role="text"))
        self.items[1]["bounds"] = [0, 12, 300, 25]
        self.assertEqual(self.score()["unmatched"], 1)
        del self.row["source_item_id"]
        self.assertEqual(self.score()["without_window"], 1)

    def test_abstentions_count_even_without_eligible_windows(self):
        self.after = deepcopy(self.before)
        self.assertEqual(self.score(), dict(differences=1, without_window=1))
        self.after.update(source_policy="local-window-v1", source_status="limit")
        self.assertEqual(self.score(), dict(differences=1, without_window=1))

    def test_rejects_changed_pairs_outside_and_reused_windows(self):
        self.row["cloud_line"] = 2
        with self.assertRaisesRegex(ValueError, "alignment changed"):
            self.score()
        self.row["cloud_line"] = 1
        self.items[1]["bounds"][1] = 180
        with self.assertRaisesRegex(ValueError, "invalid"):
            self.score()
        self.items[1]["bounds"][1] = 10
        for alignment in (self.before, self.after):
            lines = alignment["bands"][0]["lines"]
            lines.append(lines[0].copy())
        with self.assertRaisesRegex(ValueError, "reused"):
            self.score()
