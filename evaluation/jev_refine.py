"""Post-hoc synthetic experiment: adjust a single proposed line to nearby ink."""

def refine(image, box):
    """Return a new half-open box, never altered OCR pixels or additional lines."""
    left, top, right, bottom = box
    h = bottom - top
    x = max(0, left - h // 4)
    y = max(0, top - h // 2)
    band = image.crop((x, y, min(image.width, right + h // 4), min(image.height, bottom + h // 2)))
    mask = band.point([255 if v < 208 else 0 for v in range(256)])
    width = mask.width
    rows = mask.tobytes()
    groups = []
    for i in range(mask.height):
        count = rows[i * width:(i + 1) * width].count(255)
        if count * 4 >= width * 3:  # Long rules: ignore for measurement only.
            mask.paste(0, (0, i, width, i + 1))
        elif count >= max(2, width // 100):
            if not groups or i - groups[-1][1] > h // 8:
                groups.append([i, i + 1])
            else:
                groups[-1][1] = i + 1

    def overlap(group):
        a, b = group
        return min(y + b, bottom) - max(y + a, top)

    if not groups:
        return box
    best = max(groups, key=overlap)
    if overlap(best) <= 0 or sum(overlap(g) == overlap(best) for g in groups) != 1:
        return box
    a, b = best
    start, _, end, _ = mask.crop((0, a, width, b)).getbbox()
    return x + start, y + a, x + end, y + b
