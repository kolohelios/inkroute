"""Host-local, revocable permission to run one reviewed synthetic page."""

from contextlib import contextmanager
from hashlib import sha256
from itertools import islice
import os
from pathlib import Path
import re
from threading import Lock
from typing import NamedTuple

from consumer import host
from consumer.runtime import _absolute_normal


MAX_PIXELS = 4_194_304
PADDING = 12


class _ReviewKey(NamedTuple):
    page: int
    width: int
    height: int
    page_sha256: str
    rows: tuple
    pins: tuple
    planner: str
    recognizer: str
    revcity_pin: str | None


def _absolute(value):
    try:
        path = os.fspath(value) if isinstance(value, (str, Path)) else None
    except Exception as exc:
        # A caller-provided path object can run arbitrary code during conversion.
        raise ValueError("invalid path object") from exc
    if (type(path) is not str or len(path) > 4096 or not os.path.isabs(path)
            or b"\0" in os.fsencode(path)):
        raise ValueError("invalid absolute path")
    return path


def _bounded_dict(value, limit):
    if type(value) is not dict or len(value) > limit:
        raise ValueError("invalid mapping")
    # Bound the copy even if the caller grows the mapping after the size check.
    try:
        items = tuple(islice(value.items(), limit + 1))
    except RuntimeError as exc:
        raise ValueError("mapping changed during review") from exc
    if len(items) > limit or any(type(key) is not str for key, _ in items):
        raise ValueError("invalid mapping")
    snapshot = dict(items)
    if len(snapshot) != len(items):
        raise ValueError("mapping changed during review")
    return snapshot


def _worker_pins(workers):
    pins = _bounded_dict(workers, 2)
    if any(engine not in (host.VISION, host.REVCITY) for engine in pins):
        raise ValueError("invalid worker engine")
    pins = {engine: _absolute(path) for engine, path in pins.items()}
    # Reject alternate spellings rather than rewriting the actual dispatch path.
    if any(not _absolute_normal(path) for path in pins.values()):
        raise ValueError("noncanonical worker path")
    return pins


def _reviewed_regions(regions):
    if type(regions) is not list or not 1 <= len(regions) <= 512:
        raise ValueError("invalid regions")
    rows = regions[:513]
    if not 1 <= len(rows) <= 512:
        raise ValueError("invalid regions")
    ids, reviewed = set(), []
    kinds = tuple(host.RULES)
    for row in rows:
        row = _bounded_dict(row, 4)
        if row.keys() != {"id", "kind", "bbox", "origin"}:
            raise ValueError("invalid region fields")
        key, kind, box, origin = (row[k] for k in ("id", "kind", "bbox", "origin"))
        if (type(key) is not str or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", key)
                or key in ids or type(kind) is not str or kind not in kinds
                or type(origin) is not str or origin not in ("detected", "manual")
                or type(box) is not list or len(box) != 4):
            raise ValueError("invalid reviewed region")
        box = box[:5]
        if len(box) != 4 or any(type(v) is not int or not 0 <= v <= 10_000 for v in box):
            raise ValueError("invalid bbox")
        x, y, w, h = box
        if not (0 <= x < x + w <= 10_000 and 0 <= y < y + h <= 10_000):
            raise ValueError("bbox outside page or empty")
        ids.add(key)
        reviewed.append((dict(id=key, kind=kind, bbox=box), origin))
    return reviewed


def _pixel_bounds(box, width, height):
    x, y, w, h = box
    left = (x * width + 9_999) // 10_000
    top = (y * height + 9_999) // 10_000
    w = (x + w) * width // 10_000 - left
    h = (y + h) * height // 10_000 - top
    if w <= 0 or h <= 0 or (w + 2 * PADDING) * (h + 2 * PADDING) > MAX_PIXELS:
        raise ValueError("empty or oversized crop")
    return [left, top, w, h]


def _preflight(*, page, width, height, pixels, regions, workers, planner, recognizer,
               revcity_pin):
    """Validate once and return the review key and its private dispatch copies."""
    if (type(page) is not int or not 1 <= page <= 0xFFFF_FFFF
            or type(width) is not int or not 1 <= width <= MAX_PIXELS
            or type(height) is not int or not 1 <= height <= MAX_PIXELS
            or width * height > MAX_PIXELS
            or type(pixels) is not bytes or len(pixels) != width * height):
        return None
    try:
        planner, recognizer = _absolute(planner), _absolute(recognizer)
        pins = _worker_pins(workers)
        reviewed = _reviewed_regions(regions)

        # Bound all potential crops before even probing the planner. Only its
        # validated response authorizes attempts.
        bounds, active = [], set()
        attempts = 0
        for region, _ in reviewed:
            _, required = host.RULES[region["kind"]]
            if required and all(engine in pins for engine in required):
                active.update(required)
                attempts += len(required)
                if attempts > 32:
                    return None
                bounds.append(_pixel_bounds(region["bbox"], width, height))
            else:
                bounds.append(None)
    except ValueError:
        return None
    if revcity_pin is None:
        if host.REVCITY in active:
            return None
    elif type(revcity_pin) is not str or not re.fullmatch(r"[0-9a-fA-F]{64}", revcity_pin):
        return None

    rows = tuple((row["id"], row["kind"], tuple(row["bbox"]), origin)
                 for row, origin in reviewed)
    review = _ReviewKey(page, width, height, sha256(pixels).hexdigest(), rows,
                        tuple(sorted(pins.items())), planner, recognizer, revcity_pin)
    dispatch_pin = revcity_pin.lower() if host.REVCITY in active else revcity_pin
    return review, (pins, reviewed, bounds, active, dispatch_pin)


def _snapshot(**inputs):
    result = _preflight(**inputs)
    return result[0] if result is not None else None


class _Revocation:
    def __init__(self):
        self.lock = Lock()
        self.revoked = False


class _OneShotGrant:
    def __init__(self, review, revocation=None):
        self._review = review
        self._revocation = _Revocation() if revocation is None else revocation
        self._claimed = False

    def _claim_review(self, requested):
        state = self._revocation
        with state.lock:
            if self._claimed or state.revoked or requested is None or requested != self._review:
                return False
            self._claimed = True
            return True

    def revoke(self):
        """Permanently disable dispatch on grants sharing this revocation state."""
        state = self._revocation
        with state.lock:
            state.revoked = True

    def revoked(self):
        state = self._revocation
        with state.lock:
            return state.revoked

    @contextmanager
    def authorized(self):
        """Serialize one short dispatch operation with revoke; never wait for IO here."""
        state = self._revocation
        with state.lock:
            if not self._claimed or state.revoked:
                raise PermissionError(f"{self._permit_kind} permit is not authorized")
            yield


class PagePermit(_OneShotGrant):
    """One successful claim, with irreversible revocation before or during use."""

    _permit_kind = "page"

    def __init__(self, *, page, width, height, pixels, regions, workers, planner, recognizer,
                 revcity_pin=None):
        super().__init__(_snapshot(page=page, width=width, height=height, pixels=pixels,
                                   regions=regions, workers=workers, planner=planner,
                                   recognizer=recognizer, revcity_pin=revcity_pin))

    @classmethod
    def _from_review(cls, review, revocation):
        permit = cls.__new__(cls)
        _OneShotGrant.__init__(permit, review, revocation)
        return permit

    def claim(self, *, page, width, height, pixels, regions, workers, planner, recognizer,
              revcity_pin=None):
        """Consume the permit only if the requested inputs match the review."""
        # Validation and hashing must not delay revoke or an authorized dispatch.
        requested = _snapshot(page=page, width=width, height=height, pixels=pixels,
                              regions=regions, workers=workers, planner=planner,
                              recognizer=recognizer, revcity_pin=revcity_pin)
        return self._claim_review(requested)
