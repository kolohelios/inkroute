"""Synthetic whole-page forms with answer-to-reference links for VLM evaluation."""

from PIL import ImageDraw

from evaluation.page_fixtures import _Page, pages


def _form(native, kind, office, title, fields):
    p = _Page(native)
    draw = ImageDraw.Draw(p.image)
    draw.rectangle((54, 55, 906, 1065), outline=175, width=2)
    p.line(105, 100, office, size=29)
    p.line(105, 153, title, size=49)
    p.line(105, 225, "DRAFT COPY  /  FOR REVIEW", size=23, gray=80)
    p.rule(105, 276, 855, 276)

    # Small engraved-style emblems, kept apart from all reference text.
    if kind == "registration":
        draw.polygon([(759, 165), (803, 127), (847, 165)], outline=105, width=3)
        draw.rectangle((768, 165, 838, 213), outline=105, width=3)
        draw.rectangle((796, 180, 810, 213), outline=105, width=2)
        draw.rectangle((776, 176, 788, 190), outline=105, width=2)
        draw.rectangle((818, 176, 830, 190), outline=105, width=2)
        p.rule(752, 220, 854, 220)
    else:
        draw.ellipse((754, 151, 812, 209), outline=105, width=3)
        draw.ellipse((790, 151, 848, 209), outline=105, width=3)
        draw.polygon([(808, 151), (813, 138), (825, 138), (830, 151)],
                     outline=105, width=3)

    record = {}
    for row, (key, label, answer, field) in enumerate(fields):
        y = 316 + row * 172
        p.line(105, y, label, size=32)
        record[key] = None
        if answer is not None:
            record[key] = len(p.reference)
            p.line(137, y + 50, answer, field=field, style="script", size=49)
        p.rule(105, y + 122, 855, y + 122)
    return (*p.finish(kind), [record])


def vlm_pages(*, native: bool):
    """Yield (kind, grayscale image, reference lines, target records).

    Each target points to a zero-based answer-only line in the reference,
    or is None for an empty field. Portable rendering uses print throughout.
    """
    census = next(page for page in pages(native=native) if page[0] == "census")
    by_cell = {tuple(line["cell"]): i for i, line in enumerate(census[2])
               if line["cell"] is not None}
    yield (*census, [dict(name=by_cell[row, 1], birth_date=by_cell[row, 2])
                     for row in (1, 2, 3)])

    yield _form(native, "registration", "Alderwake Civil Office", "Resident Registration", (
        ("name", "Full name", "Elvra Reedmantle", "name"),
        ("birth_date", "Date of birth", "12 February 1863", "date"),
        ("address", "Home address", "8 Heron Lane, Alderwake", "other"),
        ("occupation", "Occupation", None, "other"),
    ))
    yield _form(native, "marriage", "Mereglass Civil Office", "Marriage Register", (
        ("spouse_1", "First spouse", "Corin Sedgevale", "name"),
        ("spouse_2", "Second spouse", "Vessa Larkmere", "name"),
        ("marriage_date", "Date of marriage", "29 October 1891", "date"),
        ("marriage_place", "Place of marriage", "Willow Arch Hall", "other"),
    ))
