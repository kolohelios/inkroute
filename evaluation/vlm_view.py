"""Terminal view of unapproved synthetic VLM drafts."""

from collections.abc import Iterator

from evaluation.demo_view import _escape


def _transcription(result: dict) -> Iterator[str]:
    yield f"Independent transcription ({_escape(result['status'])}):"
    text = result["plain_text"]
    if text is None:
        yield "  [no transcription]"
    elif text == "":
        yield "  [empty transcription]"
    else:
        # Only LF creates display lines. Mark every line, including empty ones.
        for line in text.split("\n"):
            yield f"  | {_escape(line)}" if line else "  |"

    counts = result.get("counts")
    if counts is None or counts.get("status") == "score_limit":
        yield "  Text score: unavailable"
    else:
        yield (f"  Text edits / reference chars: {counts['char_edits']}/{counts['char_units']} raw, "
               f"{counts['normalized_char_edits']}/{counts['normalized_char_units']} normalized")


def _structured(result: dict) -> Iterator[str]:
    yield f"Structured draft ({_escape(result['status'])}):"
    candidate = result["candidate"]
    if candidate is None:
        yield "  [no structured candidate]"
    else:
        yield f"  Proposed document type: {_escape(candidate['document_type'])}"
        if not candidate["records"]:
            yield "  [no records proposed]"
        for index, record in enumerate(candidate["records"], 1):
            yield f"  Proposed record {index}:"
            for role, value in record.items():
                label = _escape(role.replace("_", " ").capitalize())
                reading = '[no reading]' if value is None else '"' + _escape(value).replace('"', r'\"') + '"'
                yield f"    {label}: {reading}"

    counts = result.get("counts")
    if counts is None:
        yield "  Field score: unavailable"
    elif not counts["targets"]:
        yield f"  No expected fields; {counts['unsupported']} unsupported values"
    else:
        yield (f"  Field score: {counts['exact']}/{counts['targets']} normalized exact "
               f"({counts['verbatim']} verbatim); {counts['wrong']} wrong, "
               f"{counts['missing']} missing, {counts['unsupported']} unsupported")


def render(report: dict) -> str:
    """Render a validated synthetic-vlm-v2 benchmark report without reference text."""
    lines = ["Synthetic VLM candidate drafts — unapproved; review required"]
    for index, page in enumerate(report["pages"], 1):
        lines.extend(("", f"Page {index}"))
        lines.extend(_transcription(page["transcription"]))
        lines.append("")
        lines.extend(_structured(page["full"]))
    return "\n".join(lines)
