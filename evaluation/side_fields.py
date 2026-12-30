"""Score side-by-side field links on synthetic development pages only."""

import json
from pathlib import Path

from evaluation import field_pairs
from evaluation.page_fixtures import _Page, pages
from evaluation.pages import _Parser


PROTOCOL = "synthetic-side-fields-v1"
FIXTURE_COUNT = 8
_THREE_ROWS = (
    (224, "Wardmark", "Silver Lantern Office"),
    (475, "Keeper", "Maribel Alderwick"),
    (726, "Station", "North Willow Landing"),
)
_FOUR_ROWS = (
    (184, "Watchman", "Corvin Bramblemoor"),
    (374, "District", "West Alderwater Quay"),
    (564, "Permit", "Amber Market Register"),
    (754, "Season", "Early Harvest Moon"),
)


def _columns(native, key, rows, *, size=38):
    page = _Page(native)
    # Layout reads down the left column first, then down the right column.
    for x, col in ((70, 1), (450, 2)):
        for row in rows:
            if row[col] is not None:
                page.line(x, row[0], row[col], size=size)
    return page.finish(key)


def side_field_pages(*, native):
    """Yield fixture key, raster, column-ordered lines, and directed index links."""
    for key, rows in (("side_three_rows", _THREE_ROWS), ("side_four_rows", _FOUR_ROWS)):
        n = len(rows)
        yield (*_columns(native, key, rows), tuple((i, i + n) for i in range(n)))

    # Both columns contain broad, aligned prose rather than compact labels.
    yield (*_columns(native, "aligned_prose", (
        (224, "We met at the mill", "We ate at the inn"),
        (475, "The storm returns", "The moon will rise"),
        (726, "The road bends", "The stars will dim"),
    ), size=35), ())

    # The v1 detector abstains here. The remaining three true links must still
    # count in recall, with the second value absent from the reference.
    missing = tuple((y, label, None if i == 1 else value)
                    for i, (y, label, value) in enumerate(_FOUR_ROWS))
    yield (*_columns(native, "missing_side_value", missing), ((0, 4), (2, 5), (3, 6)))

    for key, image, reference in pages(native=native):
        if key in {"census", "birth_certificate"}:
            yield key, image, reference, ()

    # Short aligned fragments with modest, inconsistent width asymmetry.
    yield (*_columns(native, "aligned_short_fragments", (
        (184, "More snow", "Mist on hills"),
        (374, "We wait", "Clouds lift"),
        (564, "Warm wind", "Stars fade"),
        (754, "We rest", "We walk on"),
    ), size=37), ())

    # Two stanzas read down the page, not across it. Longer lines on the
    # right deliberately imitate the width contrast of a form.
    yield (*_columns(native, "parallel_verse", (
        (224, "Rain falls", "Above the old bridge"),
        (475, "Wind stirs", "a swallow turns west"),
        (726, "I wait", "and follows the sun"),
    )), ())


def gap_control(*, native):
    """Separate negative probe: unequal stanzas, not aligned fields."""
    return _columns(native, "unequal_verse", (
        (184, "Rain falls", "Above the old bridge"),
        (374, "Night falls", None),
        (564, "Wind stirs", "a swallow turns west"),
        (754, "I wait", "and follows the sun"),
    ))


def benchmark(binary, vision=None, *, allow_missing_value=False):
    """Keep the eight-page comparison independent of the extra negative probe."""
    protocol = "synthetic-side-fields-v2" if allow_missing_value else PROTOCOL
    result = field_pairs.run_benchmark(binary, vision, fixtures=side_field_pages,
                                       count=FIXTURE_COUNT, protocol=protocol, side_fields=True,
                                       allow_missing_value=allow_missing_value,
                                       unpaired_targets={"missing_side_value": 1})
    if allow_missing_value:
        def control(*, native):
            yield (*gap_control(native=native), ())

        probe = field_pairs.run_benchmark(binary, vision, fixtures=control, count=1,
                                          protocol="synthetic-gap-control-v1", side_fields=True,
                                          allow_missing_value=True)
        if any(probe[key] != result[key] for key in ("launcher_sha256", "worker_sha256")):
            raise ValueError("changed control configuration")
        result["gap_control"] = probe["pages"][0]
    return result


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--vision", type=Path)
    parser.add_argument("--allow-missing-value", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = benchmark(args.binary, args.vision, allow_missing_value=args.allow_missing_value)
    except (ValueError, OSError, RuntimeError):
        parser.exit(1, "side-fields benchmark failed\n")
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
