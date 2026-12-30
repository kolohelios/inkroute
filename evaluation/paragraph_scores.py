"""Count paragraph membership, text, and adjacent line joins on one page."""

from collections import defaultdict

from evaluation.metrics import normalize
from evaluation.page_scores import localized_alignment


def score_paragraphs(reference, report):
    """Score a validated draft with paragraphs against ordered reference slots.

    Exact text requires exact ordered membership and non-null paragraph text.
    Unattributed lines cannot earn credit, but their emitted joins still count.
    """
    expected = defaultdict(list)
    for i, slot in enumerate(reference):
        expected[slot["paragraph"]].append(i)
    expected_joins = {pair for group in expected.values() for pair in zip(group, group[1:])}

    detected = report["detected"]
    _, matches = localized_alignment(reference, detected)
    by_box = {tuple(detected[match]): i for i, match in enumerate(matches) if match is not None}
    by_id = {line["id"]: by_box.get(tuple(line["pixel_bounds"])) for line in report["lines"]}

    emitted = defaultdict(list)
    matched_joins = set()
    emitted_joins = 0
    for paragraph in report["paragraphs"]:
        members = tuple(by_id[line_id] for line_id in paragraph["line_ids"])
        emitted[members].append(paragraph["text"])
        emitted_joins += max(0, len(members) - 1)
        matched_joins.update(expected_joins.intersection(zip(members, members[1:])))

    exact = text_exact = 0
    for group in expected.values():
        texts = emitted.get(tuple(group), ())
        if len(texts) == 1:
            exact += 1
            text = texts[0]
            text_exact += text is not None and normalize(text) == normalize(
                " ".join(reference[i]["text"] for i in group))

    tp = len(matched_joins)
    return dict(reference_groups=len(expected), emitted_groups=len(report["paragraphs"]),
                exact_groups=exact, text_exact_groups=text_exact, join_tp=tp,
                join_fp=emitted_joins - tp, join_fn=len(expected_joins) - tp)
