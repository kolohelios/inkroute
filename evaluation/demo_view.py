"""Terminal view of a validated ordinary-print v1 synthetic draft."""

from evaluation.page_runner import _RUST_WHITESPACE

# Default-ignorable characters that Python otherwise considers printable:
# combining grapheme joiner, Hangul fillers, and variation selectors.
_INVISIBLE = frozenset("\u034f\u115f\u1160\u3164\uffa0\u180b\u180c\u180d\u180f") | {
    chr(code) for start, end in ((0xFE00, 0xFE10), (0xE0100, 0xE01F0))
    for code in range(start, end)
}


def _escape(text: str) -> str:
    return "".join(
        char if char.isprintable() and char != "\\" and char not in _INVISIBLE
        else ascii(char)[1:-1]
        for char in text
    )


def render(report: dict) -> str:
    """Render a validated draft with paragraphs, field pairs, and side fields enabled."""
    lines = report["lines"]
    output = []
    if report["reason"] is not None:
        return f"No draft lines: {_escape(report['reason'])}"

    # Separate paragraph groups without double-spacing single-line fields or cells.
    groups = [p["line_ids"] for p in report["paragraphs"]]
    breaks = {right[0] for left, right in zip(groups, groups[1:]) if len(left) > 1 or len(right) > 1}
    unresolved = 0
    for line in lines:
        line_id = line["id"]
        if line_id in breaks:
            output.append("")
        location = line_id
        if line["cell"] is not None:
            row, col = line["cell"]
            location += f" (row {row}, col {col})"
        status, text = line["status"], line["text"]
        if status == "text" and text.strip(_RUST_WHITESPACE):
            content = f"OCR: {_escape(text)}"
        else:
            unresolved += 1
            if status == "manual":
                content = "[manual]"
            elif status in ("text", "no_text"):
                content = "[blank]"
            elif status == "failed":
                content = "[failed]"
            else:
                content = f"[failed: {status}]"
        output.append(f"{location}: {content}")

    for key, label in (("field_pairs", "field pairs"), ("side_fields", "side fields")):
        if report[key]:
            links = ", ".join(f"{pair['label_line_id']} -> {pair['value_line_id']}"
                              for pair in report[key])
            output.append(f"Proposed {label}: {links}")
    output.append(f"Lines without a reading: {unresolved}/{len(lines)}")
    return "\n".join(output)
