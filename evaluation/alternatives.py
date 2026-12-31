"""Inspect a recorded synthetic line. No model, credentials or page input."""

import json
from pathlib import Path


def recorded():
    return json.loads(Path(__file__).with_name("alternatives.json").read_text(encoding="utf-8"))


def render(report):
    lines = ["Recorded synthetic RevCity reading | review required | uncalibrated scores",
             f"Original: {ascii(report['text'])}"]
    evidence = report["alternatives"]
    if evidence is None:
        return "\n".join(lines + ["No alternatives supplied."])
    lines.append("\nWords (retained path mass, not confidence)")
    for word in evidence["words"]:
        options = ", ".join(f"{ascii(c['text'])} {c['mass']:.4g}" for c in word["candidates"])
        lines.append(f"  {ascii(word['text'])}: {options or 'no compatible readings'}")
    lines.append("\nCharacter peaks (strongest other emitted symbol; blank shown separately)")
    for char in evidence["characters"]:
        other = char["competitors"][:1]
        alternative = ", ".join(f"{ascii(c['symbol'])} {c['emission']:.4g}" for c in other)
        lines.append(f"  {ascii(char['symbol'])} {char['emission']:.4g} | {alternative or '-'}"
                     f" | blank {char['blank']:.4g}")
    lines.append("\nComplete candidates (do not assemble a new line from word choices)")
    for candidate in evidence["lines"]:
        lines.append(f"  {ascii(candidate['text'])} {candidate['mass']:.4g}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(render(recorded()))
