"""Count-only scoring for ordered synthetic records."""

from itertools import zip_longest

from evaluation.metrics import edits, normalize


def score_records(expected, actual):
    """Compare normalized fields by row index and key, without rematching.

    Character units count only reference characters. Unsupported values add
    insertion edits, never denominator credit. Exact rows require a prediction.
    """
    result = dict(
        targets=0, exact=0, verbatim=0, wrong=0, missing=0, unsupported=0,
        extra_rows=max(0, len(actual) - len(expected)), exact_rows=0,
        reference_rows=len(expected), char_edits=0, char_units=0,
    )
    for reference, prediction in zip_longest(expected, actual):
        exact_row = reference is not None and prediction is not None
        keys = reference if reference is not None else prediction
        for key in keys:
            want = normalize(reference[key] or "") if reference is not None else ""
            got = normalize(prediction[key] or "") if prediction is not None else ""
            result["char_units"] += len(want)
            if want != got:
                exact_row = False
                result["char_edits"] += edits(want, got) if want and got else len(want or got)

            if want:
                if not got:
                    result["missing"] += 1
                elif want == got:
                    result["exact"] += 1
                    result["verbatim"] += reference[key] == prediction[key]
                else:
                    result["wrong"] += 1
            elif got:
                result["unsupported"] += 1
        result["exact_rows"] += exact_row

    result["targets"] = result["exact"] + result["wrong"] + result["missing"]
    return result
