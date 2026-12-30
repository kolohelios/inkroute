"""Check pre-grant decoder transport independently from Rust PNG parsing."""

from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from consumer import draft_cli


class DecoderTransportTests(unittest.TestCase):
    def test_binary_frame_and_deadline(self):
        pixels = b"\x00\n\xff\x80"
        frame = struct.pack(">4sII", b"PNG1", 2, 2) + pixels
        def check():
            pass

        with patch.object(draft_cli, "invoke", return_value=frame) as invoke:
            self.assertEqual(draft_cli._decode_page("/helper", b"png", check, 84), (2, 2, pixels))
            invoke.assert_called_once_with(["/helper", "--decode-png-v1"], b"png",
                                           4_194_304 + 12, timeout=84, check=check)

    def test_only_successful_explicit_refusal_is_invalid_image(self):
        program = """
import sys
from consumer.draft_cli import main
raise SystemExit(main(['--allow-synthetic-draft', '--page', '1', '--vision-worker', sys.argv[2]],
                      planner=sys.argv[2], layout=sys.argv[1], recognizer=sys.argv[2]))
"""
        with TemporaryDirectory() as root:
            helper = Path(root) / "layout"
            forbidden = Path(root) / "forbidden"
            marker = Path(root) / "dispatched"
            forbidden.write_text(f'#!/bin/sh\n: > "{marker}"\nexit 1\n')
            forbidden.chmod(0o700)
            for reply, status, invalid in (
                    ("b'invalid_image'", 0, True), ("b'invalid_image'", 1, False),
                    ("b'invalid_image\\n'", 0, False), ("b''", 0, False),
                    ("b'PNG1'", 0, False), ("b'PNG1' + bytes(8)", 0, False),
                    ("b'PNG1' + (2).to_bytes(4, 'big') * 2 + bytes(3)", 0, False),
                    ("bytes(4194304 + 13)", 0, False)):
                with self.subTest(reply=reply, status=status):
                    helper.write_text(f'#!{sys.executable} -IB\nimport sys\n'
                                      'assert sys.argv[1:] == ["--decode-png-v1"]\n'
                                      'sys.stdin.buffer.read()\n'
                                      f'sys.stdout.buffer.write({reply})\nraise SystemExit({status})\n')
                    helper.chmod(0o700)
                    result = subprocess.run([sys.executable, "-B", "-c", program, helper, forbidden],
                                            input=b"synthetic", capture_output=True, timeout=10,
                                            cwd=Path(__file__).resolve().parents[1])
                    self.assertEqual(result.returncode, 2 if invalid else 1)
                    self.assertEqual(result.stderr, b"inkroute draft: invalid_image\n" if invalid
                                     else b"inkroute draft: failed\n")
                    self.assertEqual(result.stdout, b"")
                    self.assertFalse(marker.exists())
