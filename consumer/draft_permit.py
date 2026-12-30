"""Host-local permission for one explicitly authorized draft page."""

from hashlib import sha256
import re
from typing import NamedTuple

from consumer.host import REVCITY, VISION
from consumer.permit import MAX_PIXELS, PagePermit, _OneShotGrant, _absolute, _pixel_bounds
from consumer.permit import _snapshot as _page_review
from consumer.runtime import _absolute_normal


_COMPARE_LINE_LIMIT = 16


class _DraftSnapshot(NamedTuple):
    page: int
    width: int
    height: int
    pixels: bytes
    planner: str
    layout: str
    recognizer: str
    vision: str | None
    classify_script: bool
    compare_lines: bool
    revcity: str | None
    revcity_pin: str | None


class _DraftReview(NamedTuple):
    page: int
    width: int
    height: int
    page_sha256: str
    planner: str
    layout: str
    recognizer: str
    vision: str | None
    classify_script: bool
    compare_lines: bool
    revcity: str | None
    revcity_pin: str | None


def _snapshot(*, page, width, height, pixels, planner, layout, recognizer, vision,
              classify_script, compare_lines, revcity, revcity_pin):
    if (type(page) is not int or not 1 <= page <= 0xFFFF_FFFF
            or type(width) is not int or not 1 <= width <= 10_000
            or type(height) is not int or not 1 <= height <= 10_000
            or width * height > MAX_PIXELS
            or type(pixels) is not bytes or len(pixels) != width * height
            or type(classify_script) is not bool or type(compare_lines) is not bool
            or (classify_script and compare_lines)):
        return None
    if compare_lines and vision is None:
        return None
    if compare_lines or revcity is not None or revcity_pin is not None:
        if (not (classify_script or compare_lines) or revcity is None or type(revcity_pin) is not str
                or not re.fullmatch(r"[0-9a-fA-F]{64}", revcity_pin)):
            return None
    try:
        planner, layout, recognizer = map(_absolute, (planner, layout, recognizer))
        vision = None if vision is None else _absolute(vision)
        revcity = None if revcity is None else _absolute(revcity)
    except ValueError:
        return None
    other_paths = (planner, layout, recognizer, vision)
    if (any(not _absolute_normal(path) for path in (*other_paths, revcity) if path is not None)
            or (revcity is not None and revcity in other_paths)):
        return None
    return _DraftSnapshot(page, width, height, pixels, planner, layout, recognizer, vision,
                          classify_script, compare_lines, revcity, revcity_pin)


def _review_key(snapshot):
    return _DraftReview(snapshot.page, snapshot.width, snapshot.height,
                        sha256(snapshot.pixels).hexdigest(), snapshot.planner,
                        snapshot.layout, snapshot.recognizer, snapshot.vision,
                        snapshot.classify_script, snapshot.compare_lines, snapshot.revcity,
                        snapshot.revcity_pin)


def _classify_line(pixels, width, box):
    # Load the optional classifier only in script mode.
    from consumer.script import classify

    label = classify(pixels, width, list(box))
    if type(label) is not dict or label.keys() != {"kind", "reason", "slant"}:
        raise ValueError("invalid script classification")
    kind, reason, slant = label["kind"], label["reason"], label["slant"]
    if (type(kind) is not str or kind not in ("print", "cursive_line", "unknown")
            or type(reason) is not str or not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", reason)
            or (slant is not None and type(slant) is not int)):
        raise ValueError("invalid script classification")
    return dict(kind=kind, reason=reason, slant=slant)


def _planner_kind(label):
    # v1 has no literal "unknown", and "unknown_line" compares. "mixed"
    # requests manual segmentation: document.run_page never dispatches it.
    return "mixed" if label["kind"] == "unknown" else label["kind"]


def _matches_detected(reviewed, detected, *, pixels, classify_script, compare_lines):
    limit = _COMPARE_LINE_LIMIT if compare_lines else 32
    if type(detected) is not list or not 1 <= len(detected) <= limit:
        return False
    boxes = detected[:limit + 1]
    if not 1 <= len(boxes) <= limit or len(boxes) != len(reviewed.rows):
        return False
    whole_page = [0, 0, reviewed.width, reviewed.height]
    for index, ((key, kind, bbox, origin), box) in enumerate(zip(reviewed.rows, boxes), 1):
        if (key, origin) != (f"line-{index}", "detected"):
            return False
        if type(box) is not list and type(box) is not tuple:
            return False
        box = list(box[:5])
        if len(box) != 4 or any(type(v) is not int for v in box) or box == whole_page:
            return False
        try:
            if _pixel_bounds(bbox, reviewed.width, reviewed.height) != box:
                return False
            expected = "unknown_line" if compare_lines else "print"
            if classify_script:
                expected = _planner_kind(_classify_line(pixels, reviewed.width, box))
        except (ImportError, ValueError):
            return False
        if kind != expected:
            return False
    return True


class DraftPermit(_OneShotGrant):
    """One successful claim and at most one derived, independently claimable permit."""

    _permit_kind = "draft"

    def __init__(self, *, page, width, height, pixels, planner, layout, recognizer, vision=None,
                 classify_script=False, compare_lines=False, revcity=None, revcity_pin=None):
        snapshot = _snapshot(page=page, width=width, height=height, pixels=pixels,
                             planner=planner, layout=layout, recognizer=recognizer, vision=vision,
                             classify_script=classify_script, compare_lines=compare_lines,
                             revcity=revcity, revcity_pin=revcity_pin)
        super().__init__(None if snapshot is None else _review_key(snapshot))
        self._derived = False

    def _claim(self, *, page, width, height, pixels, planner, layout, recognizer, vision=None,
               classify_script=False, compare_lines=False, revcity=None, revcity_pin=None):
        """Return the matching immutable dispatch snapshot, consuming this claim."""
        snapshot = _snapshot(page=page, width=width, height=height, pixels=pixels,
                             planner=planner, layout=layout, recognizer=recognizer, vision=vision,
                             classify_script=classify_script, compare_lines=compare_lines,
                             revcity=revcity, revcity_pin=revcity_pin)
        if snapshot is not None and self._claim_review(_review_key(snapshot)):
            return snapshot
        return None

    def _derive(self, *, detected, page, width, height, pixels, regions, planner, recognizer,
                workers, revcity_pin=None):
        """Bind the detected lines to the claimed page without claiming the child."""
        state = self._revocation
        with state.lock:
            if not self._claimed or state.revoked or self._derived:
                return None
        reviewed = _page_review(page=page, width=width, height=height, pixels=pixels,
                                regions=regions, planner=planner, recognizer=recognizer,
                                workers=workers, revcity_pin=revcity_pin)
        draft = self._review
        if draft is None or reviewed is None:
            return None
        pins = tuple((engine, path)
                     for engine, path in ((VISION, draft.vision), (REVCITY, draft.revcity))
                     if path is not None)
        if (reviewed.page != draft.page or reviewed.width != draft.width
                or reviewed.height != draft.height or reviewed.page_sha256 != draft.page_sha256
                or reviewed.planner != draft.planner or reviewed.recognizer != draft.recognizer
                or reviewed.pins != pins or reviewed.revcity_pin != draft.revcity_pin
                or not _matches_detected(reviewed, detected, pixels=pixels,
                                         classify_script=draft.classify_script,
                                         compare_lines=draft.compare_lines)):
            return None
        with state.lock:
            if not self._claimed or state.revoked or self._derived:
                return None
            child = PagePermit._from_review(reviewed, state)
            self._derived = True
            return child
