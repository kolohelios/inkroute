"""Host-local permission for one explicitly authorized draft page."""

from hashlib import sha256
from typing import NamedTuple

from consumer.host import VISION
from consumer.permit import MAX_PIXELS, PagePermit, _OneShotGrant, _absolute, _pixel_bounds
from consumer.permit import _snapshot as _page_review
from consumer.runtime import _absolute_normal


class _DraftSnapshot(NamedTuple):
    page: int
    width: int
    height: int
    pixels: bytes
    planner: str
    layout: str
    recognizer: str
    vision: str | None


class _DraftReview(NamedTuple):
    page: int
    width: int
    height: int
    page_sha256: str
    planner: str
    layout: str
    recognizer: str
    vision: str | None


def _snapshot(*, page, width, height, pixels, planner, layout, recognizer, vision):
    if (type(page) is not int or not 1 <= page <= 0xFFFF_FFFF
            or type(width) is not int or not 1 <= width <= 10_000
            or type(height) is not int or not 1 <= height <= 10_000
            or width * height > MAX_PIXELS
            or type(pixels) is not bytes or len(pixels) != width * height):
        return None
    try:
        planner, layout, recognizer = map(_absolute, (planner, layout, recognizer))
        vision = None if vision is None else _absolute(vision)
    except ValueError:
        return None
    if (not all(map(_absolute_normal, (planner, layout, recognizer)))
            or (vision is not None and not _absolute_normal(vision))):
        return None
    return _DraftSnapshot(page, width, height, pixels, planner, layout, recognizer, vision)


def _review_key(snapshot):
    return _DraftReview(snapshot.page, snapshot.width, snapshot.height,
                        sha256(snapshot.pixels).hexdigest(), snapshot.planner,
                        snapshot.layout, snapshot.recognizer, snapshot.vision)


def _matches_detected(reviewed, detected):
    if type(detected) is not list or not 1 <= len(detected) <= 32:
        return False
    boxes = detected[:33]
    if not 1 <= len(boxes) <= 32 or len(boxes) != len(reviewed.rows):
        return False
    whole_page = [0, 0, reviewed.width, reviewed.height]
    for index, ((key, kind, bbox, origin), box) in enumerate(zip(reviewed.rows, boxes), 1):
        if (key, kind, origin) != (f"line-{index}", "print", "detected"):
            return False
        if type(box) is not list and type(box) is not tuple:
            return False
        box = list(box[:5])
        if len(box) != 4 or any(type(v) is not int for v in box) or box == whole_page:
            return False
        try:
            if _pixel_bounds(bbox, reviewed.width, reviewed.height) != box:
                return False
        except ValueError:
            return False
    return True


class DraftPermit(_OneShotGrant):
    """One successful claim and at most one derived, independently claimable permit."""

    _permit_kind = "draft"

    def __init__(self, *, page, width, height, pixels, planner, layout, recognizer, vision=None):
        snapshot = _snapshot(page=page, width=width, height=height, pixels=pixels,
                             planner=planner, layout=layout, recognizer=recognizer, vision=vision)
        super().__init__(None if snapshot is None else _review_key(snapshot))
        self._derived = False

    def _claim(self, *, page, width, height, pixels, planner, layout, recognizer, vision=None):
        """Return the matching immutable dispatch snapshot, consuming this claim."""
        snapshot = _snapshot(page=page, width=width, height=height, pixels=pixels,
                             planner=planner, layout=layout, recognizer=recognizer, vision=vision)
        if snapshot is not None and self._claim_review(_review_key(snapshot)):
            return snapshot
        return None

    def _derive(self, *, detected, page, width, height, pixels, regions, planner, recognizer,
                workers):
        """Bind the detected lines to the claimed page without claiming the child."""
        reviewed = _page_review(page=page, width=width, height=height, pixels=pixels,
                                regions=regions, planner=planner, recognizer=recognizer,
                                workers=workers, revcity_pin=None)
        draft = self._review
        if draft is None or reviewed is None:
            return None
        pins = () if draft.vision is None else ((VISION, draft.vision),)
        if (reviewed.page != draft.page or reviewed.width != draft.width
                or reviewed.height != draft.height or reviewed.page_sha256 != draft.page_sha256
                or reviewed.planner != draft.planner or reviewed.recognizer != draft.recognizer
                or reviewed.pins != pins or not _matches_detected(reviewed, detected)):
            return None
        state = self._revocation
        with state.lock:
            if not self._claimed or state.revoked or self._derived:
                return None
            child = PagePermit._from_review(reviewed, state)
            self._derived = True
            return child
