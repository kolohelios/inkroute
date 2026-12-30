"""Post-generation, count-only scoring for synthetic VLM transcriptions."""

from itertools import pairwise

from evaluation.metrics import edits, normalize

# Match the page scorer's bounds, including for raw layout-sensitive edits.
_MAX_CHARS = 100_000
_MAX_EDIT_CELLS = 4_000_000


def _separator(left, right):
    a, b = left["cell"], right["cell"]
    if a is not None and b is not None:
        return "\t" if a[0] == b[0] else "\n"
    if a is None and b is None:
        # The census column labels lack cell tags but share a top edge and
        # occupy disjoint columns. Keep them in fixture order like the cells.
        x, y, w, _ = left["box"]
        u, v, s, _ = right["box"]
        if y == v and (x + w <= u or u + s <= x):
            return "\t"
    return "\n"


def _line_count(text):
    # Count LF-delimited lines without allocating a list for oversize replies.
    return text.count("\n") + int(bool(text) and not text.endswith("\n"))


def _over_budget(a, b):
    return max(len(a), len(b)) > _MAX_CHARS or len(a) * len(b) > _MAX_EDIT_CELLS


def _distance(a, b):
    if a == b:
        return 0
    return edits(a, b) if a and b else len(a) + len(b)


def score_transcription(reference, plain_text):
    """Compare emitted text against all fixture text, in fixture order.

    Exactness and raw edits preserve layout; normalized edits use the shared
    NFKC, casefold and whitespace normalization. None counts as no emission.
    Over-budget replies keep exactness and unit/line counts, but report null
    edit counts with status ``score_limit`` rather than truncating the text.
    """
    pieces = [reference[0]["text"]] if reference else []
    for previous, item in pairwise(reference):
        pieces.extend((_separator(previous, item), item["text"]))
    truth = "".join(pieces)
    actual = plain_text if plain_text is not None else ""
    expected = normalize(truth)
    expected_words = expected.split()
    result = dict(
        verbatim=plain_text == truth,
        char_edits=None, char_units=len(truth),
        normalized_char_edits=None, normalized_char_units=len(expected),
        word_edits=None, word_units=len(expected_words),
        reference_lines=_line_count(truth), emitted_lines=_line_count(actual),
    )
    if _over_budget(truth, actual):
        return dict(result, status="score_limit")
    emitted = normalize(actual)
    if _over_budget(expected, emitted):
        return dict(result, status="score_limit")
    result.update(char_edits=_distance(truth, actual),
                  normalized_char_edits=_distance(expected, emitted),
                  word_edits=_distance(expected_words, emitted.split()))
    return result
