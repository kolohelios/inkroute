"""Live cancellation checks with synthetic subprocesses only."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
import unittest
from unittest.mock import patch

from consumer import document, host
from consumer.permit import PagePermit


INVOKE_CHILD = """
import os
from pathlib import Path
import sys
import time

if sys.argv[1] == 'partial':
    os.write(1, b'{"version":')  # Leave stdout open; never drain stdin.
else:
    os.close(1)  # EOF does not mean the child has exited.
Path(__file__).with_name('ready').touch()
time.sleep(12)  # Finite even if cancellation is broken.
"""

WORKER = """
import fcntl
from pathlib import Path
import sys
import time

assert sys.argv[1:] == ['--inkroute-worker-v1']
header = sys.stdin.buffer.read(12)
assert header[:4] == b'INK1'
width = int.from_bytes(header[4:8], 'big')
if width != 28:  # Only the middle crop blocks (4 pixels plus padding).
    print('{"version":1,"text":"synthetic candidate"}')
else:
    root = Path(__file__).parent
    with (root / 'active.lock').open('wb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        (root / 'ready').touch()
        time.sleep(12)  # No descendants or indefinite waits on failure.
"""


class LiveCancellationTests(unittest.TestCase):
    def script(self, root, source):
        path = root / "synthetic"
        python = Path(sys.executable).resolve(strict=True)
        path.write_text(f"#!{python} -IB\n{source}", encoding="utf-8")
        path.chmod(0o700)
        return str(path)

    @contextmanager
    def revoke_on_ready(self, marker, permit):
        stop = Event()
        started = []

        def revoke():
            deadline = monotonic() + 6
            while monotonic() < deadline and not stop.wait(0.01):
                if marker.is_file():
                    started.append(monotonic())
                    permit.revoke()
                    return

        thread = Thread(target=revoke, daemon=True)
        thread.start()
        try:
            yield
            returned = monotonic()
        finally:
            stop.set()
            thread.join(timeout=1)
        self.assertFalse(thread.is_alive(), "revocation did not finish")
        self.assertTrue(started, "subprocess never reached its ready marker")
        self.assertTrue(permit.revoked())
        self.assertLess(returned - started[0], 4, "host did not cancel promptly")

    def test_invoke_revocation_during_pipe_io_and_after_eof(self):
        for mode, data in (("partial", bytes(4 * 1024 * 1024)), ("eof", b"")):
            with self.subTest(mode=mode), TemporaryDirectory(prefix="inkroute-live-") as tmp:
                root = Path(tmp).resolve()
                child = self.script(root, INVOKE_CHILD)
                args = dict(page=1, width=1, height=1, pixels=b"\0", workers={},
                            planner=child, recognizer=child, regions=[
                                dict(id="blank", kind="non_text", origin="manual",
                                     bbox=[0, 0, 10_000, 10_000])])
                permit = PagePermit(**args)
                self.assertTrue(permit.claim(**args))
                with self.revoke_on_ready(root / "ready", permit):
                    with self.assertRaises(PermissionError):
                        host.invoke([child, mode], data, 128, timeout=8, permit=permit)

    def test_packaged_page_discards_prior_candidate_and_stops_worker(self):
        names = ("INKROUTE_PLANNER_BIN", "INKROUTE_RECOGNIZE_BIN")
        planner, recognizer = bins = [os.environ.get(name, "") for name in names]
        if not any(bins) and not (os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")):
            self.skipTest("set both packaged binary paths to run the live page test")
        for name, path in zip(names, bins):
            self.assertTrue(os.path.isabs(path) and os.path.isfile(path) and os.access(path, os.X_OK),
                            f"{name} must be an absolute path to an executable file")

        with TemporaryDirectory(prefix="inkroute-live-") as tmp:
            root = Path(tmp).resolve()
            args = dict(planner=planner, recognizer=recognizer,
                        workers={host.VISION: self.script(root, WORKER)},
                        page=1, width=8, height=2, pixels=bytes(16), regions=[
                            dict(id=name, kind="print", origin="manual", bbox=[0, 0, width, 10_000])
                            for name, width in (("first", 2500), ("blocked", 5000), ("later", 10_000))
                        ])
            permit = PagePermit(**args)
            recognize = document._recognize
            answers = []

            def observe(*args, **kwargs):
                answer = recognize(*args, **kwargs)
                answers.append(answer)
                return answer

            # Observe real outcomes and fallback signals without replacing subprocess I/O.
            with (
                patch.object(document, "_recognize", side_effect=observe) as attempts,
                patch.object(document, "HOST_TIMEOUT", 8),
                patch.object(host.os, "killpg", wraps=os.killpg) as fallback,
                self.revoke_on_ready(root / "ready", permit),
            ):
                report = document.run_page(**args, enabled=True, permit=permit)

            self.assertEqual(answers[:1], [("text", "synthetic candidate")])
            self.assertIsNone(report)
            self.assertEqual(attempts.call_count, 2, "unexpected retry or later attempt")
            fallback.assert_not_called()
            # The marker was written while the worker held this lock. Never probe its PID.
            with (root / "active.lock").open("rb") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
