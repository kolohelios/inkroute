"""Exercise the page permit without launching executables or loading models."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
import unittest
from unittest.mock import patch

from consumer.document import run_page
from consumer.host import REVCITY, VISION
from consumer.permit import PagePermit


def region(id_, kind="print"):
    return dict(id=id_, kind=kind, bbox=[0, 0, 10_000, 10_000], origin="detected")


def reviewed_page():
    return dict(page=7, width=8, height=6, pixels=bytes(range(48)),
                regions=[region("first"), region("second", "non_text")],
                workers={VISION: Path("/review/vision")},
                planner=Path("/review/plan"), recognizer="/review/recognize")


class PagePermitTests(unittest.TestCase):
    def test_exact_review_before_use(self):
        for change in (
            dict(page=8), dict(width=6, height=8), dict(pixels=bytes(48)),
            dict(planner="/other/plan"), dict(recognizer="/other/recognize"),
            dict(revcity_pin="a" * 64),
        ):
            with self.subTest(fields=list(change)), patch("consumer.host.preview") as preview:
                args = reviewed_page()
                permit = PagePermit(**args)
                self.assertIsNone(run_page(**(args | change), enabled=True, permit=permit))
                preview.assert_not_called()
                self.assertTrue(permit.claim(**args))

    def test_mutating_review_does_not_change_the_snapshot(self):
        def move_region(args):
            args["regions"][0]["bbox"][:] = [0, 0, 5000, 5000]

        def change_origin(args):
            args["regions"][0]["origin"] = "manual"

        def reorder(args):
            args["regions"].reverse()

        def change_worker(args):
            args["workers"][VISION] = "/other/vision"

        for mutate in (move_region, change_origin, reorder, change_worker):
            with self.subTest(change=mutate.__name__), patch("consumer.host.preview") as preview:
                args = reviewed_page()
                permit = PagePermit(**args)
                mutate(args)
                self.assertIsNone(run_page(**args, enabled=True, permit=permit))
                preview.assert_not_called()
                # A fresh copy of the original review still matches.
                self.assertTrue(permit.claim(**reviewed_page()))

    def test_malformed_reviews_never_grant(self):
        for label, change in (
            ("page", dict(page=True)),
            ("oversized geometry", dict(width=4_194_305)),
            ("short pixels", dict(pixels=b"\0")),
            ("mutable pixels", dict(pixels=bytearray(48))),
            ("relative planner", dict(planner="plan")),
            ("worker alias", dict(workers={VISION: "/review/../vision"})),
            ("region count", dict(regions=[region(str(i), "non_text") for i in range(513)])),
            ("attempt count", dict(regions=[region(str(i)) for i in range(33)])),
            ("invalid box", dict(regions=[dict(region("first"), bbox=[0, 0, 0, 10_000])])),
            ("collapsed crop", dict(regions=[dict(region("first"), bbox=[0, 0, 1, 1])])),
            ("invalid pin", dict(revcity_pin="not a digest")),
            ("missing active pin", dict(regions=[region("first", "cursive_line")],
                                        workers={REVCITY: "/review/revcity"})),
        ):
            with self.subTest(label=label), patch("consumer.host.preview") as preview:
                valid = reviewed_page()
                args = valid | change
                permit = PagePermit(**args)
                self.assertIsNone(run_page(**args, enabled=True, permit=permit))
                preview.assert_not_called()
                self.assertFalse(permit.claim(**args))
                self.assertFalse(permit.claim(**valid))

    def test_worker_paths_and_pin(self):
        for kind, workers in (
            ("print", {VISION: Path("/review/vision")}),
            ("unknown_line", {REVCITY: Path("/review/revcity")}),
        ):
            with self.subTest(kind=kind):
                args = reviewed_page() | dict(regions=[region("first", kind)], workers=workers)
                permit = PagePermit(**args)
                self.assertTrue(permit.claim(**(args | dict(workers={
                    engine: str(path) for engine, path in workers.items()
                }))))

        args = reviewed_page() | dict(regions=[region("first", "cursive_line")],
                                      workers={REVCITY: "/review/revcity"}, revcity_pin="A" * 64)
        permit = PagePermit(**args)
        self.assertFalse(permit.claim(**(args | dict(revcity_pin="B" * 64))))
        self.assertTrue(permit.claim(**args))

    def test_revocation_is_permanent_before_or_after_claim(self):
        args = reviewed_page()
        for claim_first in (False, True):
            with self.subTest(claim_first=claim_first):
                permit = PagePermit(**args)
                self.assertFalse(permit.revoked())
                with self.assertRaises(PermissionError), permit.authorized():
                    self.fail("dispatch entered without a claim")
                if claim_first:
                    self.assertTrue(permit.claim(**args))
                    with permit.authorized():
                        pass
                    self.assertFalse(permit.claim(**args))
                permit.revoke()
                permit.revoke()
                self.assertTrue(permit.revoked())
                self.assertFalse(permit.claim(**args))
                with self.assertRaises(PermissionError), permit.authorized():
                    self.fail("dispatch entered after revocation")

    def test_revocation_serializes_with_short_dispatch(self):
        args = reviewed_page()
        permit = PagePermit(**args)
        self.assertTrue(permit.claim(**args))
        started, finished = Event(), Event()

        def revoke():
            started.set()
            permit.revoke()
            finished.set()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with permit.authorized():
                future = pool.submit(revoke)
                self.assertTrue(started.wait(5))
                self.assertFalse(finished.wait(0.05), "revoked during a dispatch")
            future.result(timeout=5)
        self.assertTrue(finished.is_set())
        with self.assertRaises(PermissionError), permit.authorized():
            self.fail("a later dispatch entered after revocation")

    def test_only_one_concurrent_claim_succeeds(self):
        args = reviewed_page()
        permit = PagePermit(**args)
        contenders = 8
        start = Barrier(contenders)

        def claim():
            start.wait(timeout=5)
            return permit.claim(**args)

        with ThreadPoolExecutor(max_workers=contenders) as pool:
            claims = [pool.submit(claim) for _ in range(contenders)]
            self.assertCountEqual([claim.result(timeout=5) for claim in claims],
                                  [True] + [False] * (contenders - 1))
