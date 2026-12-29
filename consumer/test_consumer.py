"""Exercise the independent package path supplied by check.sh, never PATH."""

from copy import deepcopy
import json
import sys
import unittest
from unittest.mock import patch

import host


def fixture(available):
    return dict(version=1, page=7, available=available, regions=[
        dict(id=f"r{i}", kind=kind, bbox=[0, 100 * i, 10000, 100])
        for i, kind in enumerate(host.RULES)
    ])


class ConsumerTests(unittest.TestCase):
    def test_package_routes_and_preserves_all_regions(self):
        for engines in ([], [host.VISION], [host.REVCITY],
                        [host.VISION, host.REVCITY], [host.REVCITY, host.VISION]):
            with self.subTest(engines=engines):
                request = fixture(engines)
                plan = host.preview(BINARY, request, enabled=True)
                self.assertIsNotNone(plan)
                self.assertEqual(plan, host.preview(BINARY, request, enabled=True))

    def test_invalid_request_leaves_manual_reader_available(self):
        request = fixture([])
        request["regions"][-1]["kind"] = {"non_text": None}
        self.assertIsNone(host.preview(BINARY, request, enabled=True))

    def test_opt_in_pin_and_version_are_required(self):
        request = fixture([])
        with patch.object(host, "invoke", return_value=b"inkroute 0.2.0\n") as invoke:
            self.assertIsNone(host.preview(BINARY, request))
            self.assertIsNone(host.preview(BINARY, request, enabled="false"))
            self.assertIsNone(host.preview("inkroute", request, enabled=True))
            invoke.assert_not_called()
            self.assertIsNone(host.preview(BINARY, request, enabled=True))
            invoke.assert_called_once_with([BINARY, "--version"], b"", 128)
        self.assertIsNone(host.preview("/not-installed/inkroute", request, enabled=True))

    def test_large_reply_and_edits_while_planning(self):
        request = fixture([host.VISION, host.REVCITY])
        request["regions"] = [dict(id=f"{i:064}", kind="unknown_line", bbox=[0, 0, 1, 1])
                              for i in range(512)]
        plan = host.preview(BINARY, request, enabled=True)
        self.assertEqual(len(plan["steps"]), 512)

        def edit_during_call(argv, data, limit):
            if argv[1] == "--version":
                return host.VERSION
            request["page"] += 1
            return json.dumps(plan).encode()

        with patch.object(host, "invoke", side_effect=edit_during_call):
            self.assertIsNone(host.preview(BINARY, request, enabled=True))

    def test_no_partial_or_mismatched_plan_is_presented(self):
        request = fixture([host.VISION])
        good = host.preview(BINARY, request, enabled=True)
        raw = json.dumps(good).encode()
        bad = [raw[:-1], raw + b"{}", b"\xff", b'{"page":7,' + raw[1:]]
        for key, value in [("review_required", False), ("review_required", 1),
                           ("policy", "future"), ("version", True), ("page", 8),
                           ("steps", good["steps"][:-1]), ("steps", good["steps"][::-1]),
                           ("extra", 0)]:
            bad.append(json.dumps({**good, key: value}).encode())
        for key, value in [("id", "stale"), ("kind", "mixed"), ("bbox", [0, 1, 2, 3])]:
            altered = deepcopy(good)
            altered["steps"][0]["region"][key] = value
            bad.append(json.dumps(altered).encode())
        for key, value in [("engines", [host.VISION]), ("missing", []), ("action", "compare")]:
            altered = deepcopy(good)
            altered["steps"][2][key] = value
            bad.append(json.dumps(altered).encode())
        for response in bad:
            with patch.object(host, "invoke", side_effect=[host.VERSION, response]):
                self.assertIsNone(host.preview(BINARY, request, enabled=True))

    def test_child_limits_and_exit_status(self):
        def child(code, timeout=5):
            return host.invoke([sys.executable, "-I", "-c", code], b"", 128, timeout)

        self.assertEqual(child("print('x' * 127)"), b"x" * 127 + b"\n")
        with self.assertRaises(ValueError):
            child("print('x' * 128)")
        with self.assertRaises(ValueError):
            child("print('{}'); raise SystemExit(2)")
        with self.assertRaises(TimeoutError):
            child("import time; time.sleep(10)", timeout=0.2)


if __name__ == "__main__":
    BINARY = sys.argv.pop(1)
    unittest.main()
