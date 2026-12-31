"""Synthetic RGB pages and visible-edge expectations for offline diagram traces."""

from PIL import Image, ImageDraw

PASTELS = ("#f7d5dc", "#d5e8fb", "#d5efda", "#f8e7be", "#e9daf7", "#cfeee9")
TEAL, PLUM, RUST = "#268078", "#8552a0", "#af5635"


def _page(centers, labels, strokes):
    image = Image.new("RGB", (800, 700), "white")
    draw = ImageDraw.Draw(image)
    # Paint the ovals over the strokes so connections meet the curved edges.
    for start, end, color in strokes:
        draw.line((start, end), fill=color, width=5)
    for i, ((x, y), label) in enumerate(zip(centers, labels)):
        draw.ellipse((x - 72, y - 38, x + 72, y + 38), fill=PASTELS[i])
        if label:
            left, top, right, bottom = draw.textbbox((0, 0), label)
            draw.text(
                (x - (left + right) // 2, y - (top + bottom) // 2),
                label,
                fill="#233963",
            )
    return image


def fixtures():
    """Yield (key, image, centers, edges), with zero-based upper/lower indices."""
    centers = [(230, 128), (570, 128), (398, 344), (470, 560)]
    edges = [(0, 2), (1, 2), (2, 3)]
    strokes = [(centers[a], centers[b], color)
               for (a, b), color in zip(edges, (TEAL, PLUM, RUST))]
    yield "converging", _page(centers, ["West", "", "Join", "Next"], strokes), centers, edges

    centers = [(204, 230), (578, 230), (204, 446), (578, 446)]
    yield "aligned", _page(centers, ["North", "", "South", ""], []), centers, []

    centers = [(350, 230), (350, 446)]
    # The vertical trace has 39 blank rows between its two stubs.
    strokes = [(centers[0], (350, 318), TEAL), ((350, 358), centers[1], TEAL)]
    yield "broken", _page(centers, ["Start", "End"], strokes), centers, []

    # A floating dash spans the entire central corridor but neither end touches a node.
    strokes = [((350, 289), (350, 387), RUST)]
    yield "detached", _page(centers, ["A", "B"], strokes), centers, []

    centers = [(274, 230), (526, 230), (274, 446), (526, 446)]
    # The same-color intersection leaves no unambiguous pairing.
    strokes = [(centers[0], centers[3], PLUM), (centers[1], centers[2], PLUM)]
    yield "crossing", _page(centers, ["One", "Two", "", "Four"], strokes), centers, []

    centers = [(150, 230), (456, 230), (650, 230), (231, 446), (385, 446), (650, 446)]
    edges = [(0, 3), (1, 4)]
    strokes = [(centers[0], centers[3], RUST), (centers[1], centers[4], TEAL),
               (centers[2], (754, 444), PLUM)]  # Passes outside the rightmost oval.
    yield "independent", _page(centers, ["Left", "Mid", "", "Down", "", "Spare"], strokes), centers, edges
