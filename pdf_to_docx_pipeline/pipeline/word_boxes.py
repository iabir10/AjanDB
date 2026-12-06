"""
Exactly where a doubtful piece of a block's text sits on the scan.

The vision model reads a page and lists the pieces of its text it isn't sure
of. It doesn't say where those pieces are, except as a rough box for the
whole paragraph. text_lines finds the block's own lines from the ink, but
can only place a piece on a line by how far into the text it comes. That
gives an outline as wide as the whole line, or two lines at a line break
(a tester's report: "[unreadable]ความรู้สึก", at the end of one line, was
outlined together with the next line).

Here Tesseract reads the block's lines on the machine (free, no network).
Its reading isn't used as text, only for where each letter it makes out
sits. The model's text is lined up against that reading (difflib), and a
piece is outlined from the letters the two agree on. Anything Tesseract
couldn't make out, such as the smudge the model wrote "[อ่านไม่ออก]" for,
lies between the agreed letters on either side. When the two readings
don't agree well enough (handwriting, which Tesseract can't read), this
gives up and the caller keeps the whole-line outline.
"""
import difflib
import re
from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from math import ceil

import cv2
import numpy as np

try:
    import pytesseract
    from PIL import Image
except ImportError:  # pragma: no cover - the pipeline's own requirements include both
    pytesseract = None

# What the model writes for something it couldn't read at all ("[อ่านไม่ออก]",
# "[illegible]"). Each one is lined up as a single _UNREAD letter, which
# matches nothing Tesseract reads.
_PLACEHOLDER_RE = re.compile(r"\[[^\[\]\n]{1,40}\]")
_UNREAD = ""
# How many letters' worth of the page a placeholder is counted as, when a
# stretch the readings disagree on is shared out between its letters.
_PLACEHOLDER_LETTERS = 4
# Letters in a row the two readings must agree on before the match counts.
# One or two letters ("า", "่า") agree by chance all over a page.
_MIN_RUN = 3
# A run this long is kept wherever it falls (see _trusted_runs).
_SURE_RUN = 6
# The share of the model's letters Tesseract must agree on, or nothing is placed.
_MIN_AGREEMENT = 0.5
# Characters spelt the way Tesseract spells them: it reads Thai "ำ" as
# "ํ" + "า" and often "แ" as "เ" + "เ".
_SPELLING = {"ำ": "ํา", "แ": "เเ"}
_THAI_DIGITS = {chr(0x0E50 + d): str(d) for d in range(10)}
_INVISIBLE = "​‌‍⁠﻿"
# The narrowest outline, as a share of the line's height: one thin letter
# or an empty gap is still something to see.
_MIN_WIDTH = 0.6


def locate(gray: np.ndarray, blocks: list, workers: int = 4) -> list[list]:
    """For each block in `blocks`, and for each of its phrases, the boxes
    (pixel (left, top, right, bottom)) that hold exactly that piece of the
    block's text. There is one box per line the piece runs over, in reading
    order, or None where the piece can't be pinned down.

    Each block is (lines, text, phrases). The blocks are in reading order;
    `lines` are the block's own lines on the page (text_lines.lines_per_block),
    `text` is the model's reading of the block, and `phrases` are the pieces
    of it to find. The lines either side of a block are read too: a block's
    share of the page's lines can be a line off."""
    results = [[None] * len(phrases or []) for _, _, phrases in blocks]
    if gray is None or not _tesseract_ready():
        return results
    plans = {}
    for i, (lines, text, phrases) in enumerate(blocks):
        language = _language(text or "")
        if not (lines and text and phrases and language):
            continue
        own = [tuple(line) for line in lines]
        before = next((tuple(blocks[j][0][-1]) for j in range(i - 1, -1, -1) if blocks[j][0]), None)
        after = next((tuple(blocks[j][0][0]) for j in range(i + 1, len(blocks)) if blocks[j][0]), None)
        before = before if before and before not in own else None
        after = after if after and after not in own else None
        path = ([before] if before else []) + own + ([after] if after else [])
        plans[i] = (path, 1 if before else 0, len(own), language)
    keys = sorted({(line, language) for path, _, _, language in plans.values() for line in path})
    if not keys:
        return results
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(keys)))) as pool:
        readings = dict(zip(keys, pool.map(lambda key: _read_line(gray, *key), keys)))
    for i, (path, first, count, language) in plans.items():
        read = [readings[(line, language)] for line in path]
        if any(reading is None for reading in read):
            continue
        _, text, phrases = blocks[i]
        results[i] = _place(path, first, count, read, text, phrases)
    return results


@lru_cache(maxsize=1)
def _installed_languages() -> frozenset:
    try:
        return frozenset(pytesseract.get_languages(config=""))
    except Exception:  # no Tesseract on this machine
        return frozenset()


def _tesseract_ready() -> bool:
    return pytesseract is not None and bool(_installed_languages())


def _language(text: str) -> str | None:
    """Tesseract's language pack(s) for `text`, from its own letters (the
    model's language code is a guess per block and can be missing): Thai,
    with English added when a fair share of it is in Latin letters, or
    English, or Simplified Chinese. None if that pack isn't installed."""
    thai = sum(1 for ch in text if "฀" <= ch <= "๿")
    latin = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    chinese = sum(1 for ch in text if "一" <= ch <= "鿿")
    if thai and thai >= chinese:
        wanted = ["tha", "eng"] if latin > 0.2 * (thai + latin) else ["tha"]
    elif chinese:
        wanted = ["chi_sim"]
    elif latin:
        wanted = ["eng"]
    else:
        return None
    installed = _installed_languages()
    if wanted[0] not in installed:
        return None
    return "+".join(code for code in wanted if code in installed)


def _spelt(ch: str) -> str:
    """One character as the letters it's lined up by: none for a space,
    Thai digits as 0-9, lower case, and "ำ"/"แ" spelt as Tesseract spells them."""
    if ch.isspace() or ch in _INVISIBLE:
        return ""
    ch = _THAI_DIGITS.get(ch, ch).lower()
    return "".join(_SPELLING.get(c, c) for c in ch)


def _letters(text: str) -> tuple[str, list[int]]:
    """`text` as the letters it's lined up by (see _spelt), each placeholder
    as one _UNREAD, and for each letter, its position in `text`."""
    letters, at = [], []
    pos = 0
    for match in [*_PLACEHOLDER_RE.finditer(text), None]:
        stop = match.start() if match else len(text)
        for k in range(pos, stop):
            for letter in _spelt(text[k]):
                letters.append(letter)
                at.append(k)
        if match:
            letters.append(_UNREAD)
            at.append(match.start())
            pos = match.end()
    return "".join(letters), at


def _read_line(gray: np.ndarray, line: tuple, language: str):
    """What Tesseract makes out on one line: (letters, ink). `letters` are in
    reading order, each with its box on the page: [(letter, (left, top,
    right, bottom))]. `ink` is (x, counts): from page column x on, how many
    pixels of ink each column of the line holds. None if Tesseract failed."""
    left, top, right, bottom = line
    height, width = gray.shape[:2]
    margin = max(3, (bottom - top) // 8)
    x0, y0 = max(0, left - margin), max(0, top - margin)
    x1, y1 = min(width, right + margin), min(height, bottom + margin)
    crop = gray[y0:y1, x0:x1]
    if crop.size == 0:
        return [], (x0, np.zeros(0, int))
    # In black and white: on the grey of a thin page's back showing through,
    # Tesseract misread a whole clean line of a book page as nonsense.
    _, black_white = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    ink = (x0, _body_ink(black_white[top - y0:bottom - y0] == 0))
    # Small print is read far better at twice the size.
    scale = 2 if bottom - top < 32 else 1
    if scale > 1:
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        _, black_white = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    crop = black_white
    try:
        rows = pytesseract.image_to_boxes(Image.fromarray(crop), lang=language, config="--psm 7")
    except Exception:
        return None
    letters = []
    crop_height = crop.shape[0]
    for row in rows.splitlines():
        parts = row.rsplit(" ", 5)
        if len(parts) != 6:
            continue
        try:
            bx0, by0, bx1, by1 = (int(v) for v in parts[1:5])
        except ValueError:
            continue
        # Tesseract counts y up from the bottom of the image.
        box = (x0 + bx0 / scale, y0 + (crop_height - by1) / scale,
               x0 + bx1 / scale, y0 + (crop_height - by0) / scale)
        box = _fitted(box, ink, bottom - top)
        letters.extend((letter, box) for letter in _spelt(parts[0]))
    return letters, ink


def _fitted(box: tuple, ink, line_height: int) -> tuple:
    """A letter's box from Tesseract, widened over the ink it touches when
    it's too narrow to hold a letter: Tesseract places some letters only
    roughly, a "j" as a line at the right end of its stroke."""
    left, top, right, bottom = box
    if right - left >= 0.25 * line_height:
        return box
    first, counts = ink
    count = lambda c: counts[c - first] if 0 <= c - first < len(counts) else 0  # noqa: E731
    reach = 0.25 * line_height
    x0, x1 = int(round(left)), int(round(right))
    while x0 > left - reach and count(x0 - 1):
        x0 -= 1
    while x1 < right + reach and count(x1 + 1):
        x1 += 1
    return (min(left, x0), top, max(right, x1), bottom)


def _body_ink(dark: np.ndarray) -> np.ndarray:
    """How much ink each column of a line holds in the band its letters'
    bodies share. Thai marks above and below a letter can hang over the gap
    to the next one, so the gaps between letters show up only there."""
    rows = dark.sum(axis=1)
    if not rows.any():
        return np.zeros(dark.shape[1], int)
    core = np.flatnonzero(rows >= 0.5 * rows.max())
    return dark[core[0]:core[-1] + 1].sum(axis=0)


def _gap_near(ink, x: float, reach: float, outward: int) -> float:
    """Where an outline's side near `x` can run between two letters: the
    middle of the nearest gap with no ink (within `reach`; of two equally
    near, the one on the `outward` side, -1 left or 1 right). With no gap
    that close, the emptiest column within half that reach. `ink` is as
    from _read_line."""
    first, counts = ink
    count = lambda c: counts[c - first] if 0 <= c - first < len(counts) else 0  # noqa: E731
    near = round(x)
    for step in range(int(reach) + 1):
        for c in (near + outward * step, near - outward * step):
            if count(c) == 0:
                # The gap's middle, not reaching further than `reach` from
                # where it was found (past a line's end the gap goes on).
                a = b = c
                while a > c - reach and count(a - 1) == 0:
                    a -= 1
                while b < c + reach and count(b + 1) == 0:
                    b += 1
                return (a + b) / 2
    columns = range(int(np.ceil(x - reach / 2)), int(x + reach / 2) + 1)
    return float(min(columns, key=lambda c: (count(c), abs(c - x)))) if columns else x


def _trusted_runs(blocks) -> list[tuple[int, int, int]]:
    """The runs of letters the two readings agree on (difflib's matching
    blocks), without the ones that agree by chance. Those are runs under
    _MIN_RUN anywhere, and short runs at either end that Tesseract's reading
    had to jump to: three letters ("การ", "ที่") can match on the line next to
    the block, and would stretch a phrase's outline out to them."""
    runs = [(a, b, size) for a, b, size in blocks if size >= _MIN_RUN]

    def jumped(near, far):
        (a1, b1, n1), (a2, b2, n2) = sorted([near, far])
        model_gap, read_gap = a2 - (a1 + n1), b2 - (b1 + n1)
        return read_gap - model_gap > max(8, 2 * model_gap)

    while len(runs) > 1 and runs[0][2] < _SURE_RUN and jumped(runs[1], runs[0]):
        runs.pop(0)
    while len(runs) > 1 and runs[-1][2] < _SURE_RUN and jumped(runs[-2], runs[-1]):
        runs.pop()
    return runs


def _place(path: list, first: int, count: int, read: list, text: str, phrases: list) -> list:
    """Each phrase's boxes (see locate), or None. `path`: the lines read, in
    reading order, the block's own `count` lines starting at `first`;
    `read`: what Tesseract made out on each (see _read_line)."""
    model, at = _letters(text)
    inks = [ink for _, ink in read]
    stream = [(letter, n, box) for n, (letters, _) in enumerate(read) for letter, box in letters]
    matcher = difflib.SequenceMatcher(None, model, "".join(s[0] for s in stream), autojunk=False)
    runs = _trusted_runs(matcher.get_matching_blocks())
    readable = len(model) - model.count(_UNREAD)
    if not readable or sum(size for _, _, size in runs) < _MIN_AGREEMENT * readable:
        return [None] * len(phrases)
    seen = {a + k: b + k for a, b, size in runs for k in range(size)}

    # A place on the page as a distance along the lines read, one after the
    # other, so a stretch can run on from the end of one line to the next.
    # The block's own lines count from the left edge of its text to the right
    # edge: a smudge at a line's end or start is too pale to be ink to
    # text_lines, so the line found stops short of it.
    own = path[first:first + count]
    column = (min(line[0] for line in own), max(line[2] for line in own))
    lefts = [min(line[0], column[0]) if first <= n < first + count else line[0]
             for n, line in enumerate(path)]
    rights = [max(line[2], column[1]) if first <= n < first + count else line[2]
              for n, line in enumerate(path)]
    widths = [max(1, right - left) for left, right in zip(lefts, rights)]
    offsets = [0]
    for w in widths:
        offsets.append(offsets[-1] + w)

    def along(n: int, x: float) -> float:
        return offsets[n] + min(max(x - lefts[n], 0), widths[n])

    def edge(k: int, side: int) -> float:  # side 0: left edge, 2: right edge
        _, n, box = stream[seen[k]]
        return along(n, box[side])

    text_start, text_end = offsets[first], offsets[first + count]
    weight = [_PLACEHOLDER_LETTERS if letter == _UNREAD else 1 for letter in model]
    per_line = sum(weight) / count
    line_height = float(np.median([line[3] - line[1] for line in path]))

    def stretch(s: int, e: int):
        """Where model letters [s, e) are, as (start, end) along the lines;
        None when a stretch the readings disagree on is too long to trust."""
        lo, hi = None, None
        k = s
        while k < e:
            if k in seen:
                lo = edge(k, 0) if lo is None else min(lo, edge(k, 0))
                hi = edge(k, 2) if hi is None else max(hi, edge(k, 2))
                k += 1
                continue
            # A stretch Tesseract read differently, or couldn't read: it lies
            # between the agreed letters either side, shared out by letter.
            g0, g1 = k, k
            while g0 > 0 and g0 - 1 not in seen:
                g0 -= 1
            while g1 < len(model) and g1 not in seen:
                g1 += 1
            begin = edge(g0 - 1, 2) if g0 > 0 else text_start
            end = edge(g1, 0) if g1 < len(model) else text_end
            end = max(begin, end)
            if end - begin > 1.5 * max(widths):
                return None
            total = sum(weight[g0:g1])
            part_lo = begin + (end - begin) * sum(weight[g0:max(s, g0)]) / total
            part_hi = begin + (end - begin) * sum(weight[g0:min(e, g1)]) / total
            lo = part_lo if lo is None else min(lo, part_lo)
            hi = part_hi if hi is None else max(hi, part_hi)
            k = g1
        return (lo, hi) if lo is not None else None

    # Every letter Tesseract made out, as (start, end) along the lines, by line.
    spans_on = {}
    for _, n, box in stream:
        spans_on.setdefault(n, []).append((along(n, box[0]), along(n, box[2])))

    def line_at(p: float) -> int:
        return max(0, min(len(path) - 1, bisect_right(offsets, p) - 1))

    def framed(lo: float, hi: float) -> tuple[float, float]:
        """`lo`-`hi` with each end moved halfway out to the next letter on its
        line: an outline then runs between the letters, not along the edge
        of the phrase's first and last ones, which Tesseract places only to
        a few pixels. With no letter near, a little way out."""
        margin = 0.15 * line_height
        n = line_at(lo)
        before = [end for _, end in spans_on.get(n, []) if end <= lo + 0.5]
        if before and lo - max(before) < line_height:
            lo = (lo + max(before)) / 2
        else:
            lo = max(offsets[n], lo - margin)
        n = line_at(max(lo, hi - 1e-6))
        after = [start for start, _ in spans_on.get(n, []) if start >= hi - 0.5]
        if after and min(after) - hi < line_height:
            hi = (hi + min(after)) / 2
        else:
            hi = min(offsets[n + 1], hi + margin)
        return lo, hi

    def snapped(lo: float, hi: float) -> tuple[float, float]:
        """`lo`-`hi` with each end moved to the nearest gap between letters
        on the scan itself: Tesseract's letter boxes are a few pixels out,
        and an outline through a letter hides it."""
        reach = 0.25 * line_height
        n = line_at(lo)
        lo = along(n, _gap_near(inks[n], lefts[n] + lo - offsets[n], reach, -1))
        n = line_at(max(lo, hi - 1e-6))
        return lo, max(lo, along(n, _gap_near(inks[n], lefts[n] + hi - offsets[n], reach, 1)))

    out = []
    for phrase in phrases:
        start = text.find(phrase) if phrase else -1
        if start < 0:
            out.append(None)
            continue
        s, e = bisect_left(at, start), bisect_left(at, start + len(phrase))
        found = stretch(s, e) if s < e else None
        if found is None:
            out.append(None)
            continue
        lo, hi = snapped(*framed(*found))
        narrowest = _MIN_WIDTH * line_height
        if hi - lo < narrowest:
            # Widened about its middle, within the line the middle is on.
            n = line_at((lo + hi) / 2)
            middle = min(max((lo + hi) / 2, offsets[n] + narrowest / 2), offsets[n + 1] - narrowest / 2)
            lo, hi = max(offsets[n], middle - narrowest / 2), min(offsets[n + 1], middle + narrowest / 2)
        boxes = []
        for n, line in enumerate(path):
            a, b = max(lo, offsets[n]), min(hi, offsets[n + 1])
            # Not a sliver at a line's very end or start: the stretch between
            # the last letter agreed on one line and the first on the next.
            if b - a >= min(hi - lo, 0.3 * line_height):
                boxes.append((int(lefts[n] + a - offsets[n]), line[1],
                              int(ceil(lefts[n] + b - offsets[n])), line[3]))
        # A piece running over more lines than its length could fill (plus
        # one for a line break) means the readings were lined up wrong.
        if not boxes or len(boxes) > ceil(sum(weight[s:e]) / per_line) + 1:
            out.append(None)
            continue
        out.append(boxes)
    return out
