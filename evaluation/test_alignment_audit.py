"""Synthetic checks only. Inputs are saved strings, not recognition jobs."""

from copy import deepcopy
import unittest

from evaluation.alignment_audit import audit


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.reference = "Historical manuscript collection\nBlue mountain railway\nShort"
        self.cloud = "Historical manuscript collection\n\nBlue mountain railway\nShort\nExtra"
        self.items = [dict(role="band", status="candidate", id=2, attempts=[dict(
            text="Historlcal manuscrlpt collection\r\n\r\nBlue mountain railway\nShort")]),
            dict(role="band", status="failed"), dict(role="writing")]
        self.old = dict(policy="band-lines-v1", status="ready", unplaced_cloud_lines=[1, 5],
                        bands=[dict(item_id=2, lines=[
                            dict(local_line=1, cloud_line=None, status="unplaced"),
                            dict(local_line=3, cloud_line=3, status="same"),
                            dict(local_line=4, cloud_line=4, status="same")])])
        self.new = deepcopy(self.old)
        self.new.update(policy="band-lines-v2", spelling="checked", unplaced_cloud_lines=[5])
        self.rows = self.new["bands"][0]["lines"]
        self.rows[0].update(cloud_line=1, status="different", basis="spelling")

    def score(self):
        return audit(self.items, self.cloud, self.old, self.new, self.reference)

    def test_counts_and_inconclusive(self):
        self.assertEqual(self.score(), {"word": {"agree": 1, "inconclusive": 1},
                                        "spelling": {"agree": 1}})
        self.cloud = self.cloud.replace("Historical manuscript collection", "Blue mountain railway")
        self.assertEqual(self.score()["spelling"], {"conflict": 1})
        self.reference += "\nBlue mountain railway"
        self.assertEqual(self.score()["spelling"], {"inconclusive": 1})

    def test_rejects_displacement_and_broken_coverage(self):
        for change in [dict(cloud_line=1), dict(local_line=2), dict(status="different")]:
            old = self.rows[1]
            self.rows[1] = old | change
            with self.assertRaises(ValueError):
                self.score()
            self.rows[1] = old
        self.rows[1] = old | dict(cloud_line=None, status="unplaced")
        with self.assertRaisesRegex(ValueError, "cloud coverage"):
            self.score()
        self.new["unplaced_cloud_lines"] = [3, 5]
        with self.assertRaisesRegex(ValueError, "displaced"):
            self.score()
