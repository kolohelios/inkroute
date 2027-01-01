"""Synthetic post-run accounting. No public dataset or model needed."""

import unittest

from evaluation.bentham_priority import compare, compare_recovery


def report(version, readings):
    engine = "aps_trocr_18c_obb"
    header = dict(engine=engine, policy=f"historical-lines-v{version}", runtime_sha256="pin",
                  attempts=len(readings), comparison_limit=2)
    if version in (2, 3):
        header["item_ids"] = [k for k in (2, 3, 1) if k in readings]
    items = []
    for key, role in enumerate(("text", "writing", "writing"), 1):
        primary = dict(text="Blue hill hill", frame_sha256=str(key))
        item = dict(id=key, role=role, attempts=[primary], bounds=[10, key * 20, 100, 10])
        if key in readings:
            text = readings[key]
            attempt = dict(engine=engine, frame_sha256=str(key), runtime_sha256="pin",
                           status="candidate" if text else "failed", text=text)
            item["recovery"] = dict(attempts=[attempt])
        items.append(item)
    return dict(source_png_sha256="source", items=items, recovery=dict(historical=header))


class PriorityTests(unittest.TestCase):
    lines = [dict(coords=[(10, 40), (109, 49)], text="Blue road hill hill")]

    def test_displacement_not_just_more_text(self):
        result = compare(report(1, {1: "Other", 3: "Short"}),
                         report(3, {2: "Road road hill", 3: "Shorter"}), self.lines)
        self.assertEqual(result["coverage"]["changed"], 1)
        self.assertEqual(result["displaced"]["unmatched"], 1)
        self.assertEqual(result["after"]["unmatched"], 1)
        gained = result["gained"]
        self.assertEqual(gained["matched"], 1)
        self.assertEqual((gained["additional"], gained["missing"], gained["extra"]), (1, 2, 1))
        self.assertEqual((gained["vision_edits"], gained["aps_edits"]), (1, 2))

    def test_failures_are_deletions_and_matching_precedes_selection(self):
        a, b = report(1, {2: None}), report(3, {3: "Blue road hill hill"})
        # A nearby proposal is not allowed to take the exact match just
        # because it received a better reading or was the only dispatch.
        for r in (a, b):
            r["items"][2]["bounds"][1] = 41
        a["items"][1]["recovery"]["attempts"][0]["text"] = self.lines[0]["text"]
        result = compare(a, b, self.lines)
        self.assertEqual(result["displaced"]["failed"], 1)
        self.assertEqual(result["displaced"]["aps_edits"], 4)
        self.assertEqual(result["gained"]["unmatched"], 1)
        self.assertEqual(result["gained"]["aps_exact"], 0)

    def test_changed_runtime_requires_explicit_accounting_and_same_cap(self):
        a, b = report(1, {}), report(3, {})
        b["recovery"]["historical"]["runtime_sha256"] = "new"
        with self.assertRaisesRegex(ValueError, "runtime"):
            compare(a, b, self.lines)
        self.assertEqual(compare(a, b, self.lines, reprovisioned=True)["coverage"]["pin_changed"], 1)
        b["recovery"]["historical"]["comparison_limit"] = 1
        with self.assertRaisesRegex(ValueError, "cap"):
            compare(a, b, self.lines, reprovisioned=True)

    def test_recovery_tracks_displaced_visual_readings_and_distinct_page_words(self):
        a, b = report(3, {}), report(3, {2: "road road hill"})
        for version, r in enumerate((a, b), 3):
            r["recovery"].update(policy=f"local-recovery-v{version}", attempt_limit=1, attempts=1)
            for item in r["items"]:
                item["attempts"][0]["status"] = "candidate"
            r["items"].append(dict(id=4, role="label", attempts=[dict(status="unread")]))
        a["items"][-1]["recovery"] = dict(attempts=[
            dict(engine="apple_vision", status="candidate", text="Lane lane hill")])
        result = compare_recovery(a, b, self.lines + [dict(text="lane", coords=[(0, 0), (1, 1)])])
        self.assertEqual(result["gained"]["matched"], 1)
        self.assertEqual(result["visual"]["lost_candidate"], 1)
        self.assertEqual(result["vocabulary"]["gained_reference"], 1)
        self.assertEqual(result["vocabulary"]["lost_reference"], 1)
        self.assertEqual(result["vocabulary"]["lost_other"], 0)
        with self.assertRaisesRegex(ValueError, "policies"):
            compare_recovery(b, a, self.lines)
        a["recovery"]["attempts"] = 0
        with self.assertRaisesRegex(ValueError, "budget"):
            compare_recovery(a, b, self.lines)
        a["items"][-1]["recovery"]["attempts"][0]["engine"] = "trocr_small_handwritten"
        with self.assertRaisesRegex(ValueError, "visual"):
            compare_recovery(a, b, self.lines)

    def test_shared_recovery_checks_primary_budget_and_comparison_share(self):
        a, b = report(3, {}), report(3, {2: "New"})
        for v, r in enumerate((a, b), 4):
            r["budget"] = dict(batch_attempts=[32, 32, 27])
            r["recovery"].update(policy=f"local-recovery-v{v}", attempt_limit=5, attempts=v - 4)
            for item in r["items"]:
                item["attempts"][0]["status"] = "candidate"
        header = b["recovery"]["historical"]
        header["line_share"] = 2
        result = compare_recovery(a, b, self.lines, shared=True)
        self.assertEqual(result["gained"]["attempts"], 1)
        with self.assertRaisesRegex(ValueError, "policies"):
            compare_recovery(a, b, self.lines)
        for share in (-1, True, 3):
            header["line_share"] = share
            with self.assertRaisesRegex(ValueError, "share"):
                compare_recovery(a, b, self.lines, shared=True)
        header["line_share"] = 2
        b["budget"]["batch_attempts"][-1] = 32
        with self.assertRaisesRegex(ValueError, "page budget"):
            compare_recovery(a, b, self.lines, shared=True)

    def test_rejects_changed_primary_frame_and_wrong_order(self):
        a, b = report(1, {}), report(2, {1: "Old", 2: "New"})
        b["items"][0]["bounds"][0] += 1
        with self.assertRaisesRegex(ValueError, "primary"):
            compare(a, b, self.lines)
        b = report(2, {1: "Old", 2: "New"})
        b["recovery"]["historical"]["item_ids"] = [1, 2]
        with self.assertRaisesRegex(ValueError, "order"):
            compare(a, b, self.lines, pilot=True)
        b = report(3, {1: "Old", 2: "New"})
        b["recovery"]["historical"]["item_ids"] = [2, 2]
        with self.assertRaisesRegex(ValueError, "dispatch IDs"):
            compare(a, b, self.lines)
        b["items"][0]["recovery"]["attempts"][0]["frame_sha256"] = "changed"
        with self.assertRaisesRegex(ValueError, "attempt"):
            compare(a, b, self.lines)
