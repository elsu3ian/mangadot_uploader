"""Double pages that were cut in two: finding the pages that belong together, and joining them.

No Qt and no imports from this package, like compressor.py, which this is a part of.
"""

_ROWS = 256                 # an edge is compared as this many brightness values
_SLIDE = 3                  # and may sit this many of them higher or lower


def edges(small):
    """(left, right): the brightness down both sides of a page. None for a side where
    nothing is drawn up to the edge."""
    grey = small.convert("L")
    strip = max(1, round(grey.width * 0.012))
    found = []
    for box in ((0, 0, strip, grey.height), (grey.width - strip, 0, grey.width, grey.height)):
        column = list(grey.crop(box).resize((1, _ROWS), 4).tobytes())       # 4 = box filter
        smooth = [sum(column[max(0, i - 2):i + 3]) / len(column[max(0, i - 2):i + 3]) for i in range(_ROWS)]
        middle = sum(smooth) / _ROWS
        spread = (sum((v - middle) ** 2 for v in smooth) / _ROWS) ** 0.5
        found.append(smooth if spread > 14 else None)
    return tuple(found)


def match(one, other) -> float:
    """How well two edges continue each other: 0 (not at all) to 1."""
    if one is None or other is None:
        return 0.0
    best = 0.0
    for slide in range(-_SLIDE, _SLIDE + 1):
        a, b = one[max(0, slide):_ROWS + min(0, slide)], other[max(0, -slide):_ROWS - max(0, slide)]
        mean_a, mean_b = sum(a) / len(a), sum(b) / len(b)
        together = sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b))
        size = (sum((x - mean_a) ** 2 for x in a) * sum((y - mean_b) ** 2 for y in b)) ** 0.5
        apart = sum(abs(x - y) for x, y in zip(a, b)) / len(a)
        if size and apart < 32:
            best = max(best, together / size)
    return best


def can_join(size, next_size) -> bool:
    """Two upright pages. A page that is wide already is a whole spread."""
    return bool(size and next_size) and size[0] < size[1] and next_size[0] < next_size[1]


def find_pairs(pages, right_to_left):
    """pages: [(size, edges)] in reading order, size None for one that can't be read.
    Returns ({index of the first page}, how sure that is in total)."""
    scores = []
    for i in range(len(pages) - 1):
        (size, sides), (next_size, next_sides) = pages[i], pages[i + 1]
        if not can_join(size, next_size) or max(size[1] / size[0], next_size[1] / next_size[0]) > 2.2:
            continue
        shape, next_shape = size[0] / size[1], next_size[0] / next_size[1]
        if abs(shape - next_shape) > 0.08 * shape:
            continue
        score = match(sides[0], next_sides[1]) if right_to_left else match(sides[1], next_sides[0])
        if score > 0.8:
            scores.append((score, i))
    pairs, total = set(), 0.0
    for score, i in sorted(scores, reverse=True):
        if not {i - 1, i, i + 1} & pairs:
            pairs.add(i)
            total += score
    return pairs, total


def join(first, second, right_to_left):
    """Both pages beside each other in one picture. `first` is the one that is read first."""
    from PIL import Image
    height = max(first.height, second.height)
    mode = first.mode if first.mode == second.mode else "RGBA" if "A" in first.mode + second.mode else "RGB"
    halves = [im if im.height == height else im.resize((round(im.width * height / im.height), height), Image.Resampling.LANCZOS)
              for im in (im.convert(mode) for im in (first, second))]
    if right_to_left:
        halves.reverse()
    whole = Image.new(mode, (halves[0].width + halves[1].width, height))
    whole.paste(halves[0], (0, 0))
    whole.paste(halves[1], (halves[0].width, 0))
    return whole
