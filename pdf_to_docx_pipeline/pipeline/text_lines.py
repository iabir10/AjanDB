"""
Where the printed (or written) lines of one block sit on the scan.

A vision model gives one box per paragraph, and only roughly - it reads the
page, it doesn't measure it. Outlining a doubtful word with that box put a
frame around most of a book page, with its edges cutting through the
letters (a tester's report). This finds each line of the block from the
ink itself, so a doubtful word can be outlined on just its own line, and a
block's frame can sit just outside its text.

Classical image work only - no model call, nothing billed.
"""
import cv2
import numpy as np

# Ink counts as text up to this much paler (0-255) than the darkest ink in
# view, and no paler than the paper/ink split (Otsu): pen and print have a
# near-black core, so the pale grey of a thin book page's back showing
# through stays out, while a page written all in pale pencil - with no dark
# core at all - is still read.
_INK_RANGE = 100
# How far around the model's box to look for its text: its box is approximate.
_SEARCH_MARGIN = 0.012  # of the page's width/height


def _ink_threshold(region: np.ndarray) -> float | None:
    """The grey level up to which `region` counts as ink, or None when
    nothing in it is dark enough to be writing."""
    darkest = float(np.percentile(region, 0.5))
    if darkest > 200:
        return None
    otsu, _ = cv2.threshold(region, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return min(float(otsu), darkest + _INK_RANGE)


def find_lines(gray: np.ndarray, bbox_px) -> list[tuple[int, int, int, int]]:
    """Pixel (left, top, right, bottom) of each text line inside `bbox_px` on
    the grayscale page `gray`, top to bottom. Empty when no line stands out
    (a blank region, a photo)."""
    if gray is None or not bbox_px:
        return []
    height, width = gray.shape[:2]
    left, top, right, bottom = (int(v) for v in bbox_px)
    if right <= left or bottom <= top:
        return []
    mx, my = int(_SEARCH_MARGIN * width), int(_SEARCH_MARGIN * height)
    x0, y0 = max(0, left - mx), max(0, top - my)
    x1, y1 = min(width, right + mx), min(height, bottom + my)
    region = gray[y0:y1, x0:x1]
    if region.size == 0:
        return []

    threshold = _ink_threshold(region)
    if threshold is None:
        return []
    ink = _writing(region <= threshold, width)
    rows = ink.sum(axis=1).astype(float)
    # A row inked most of the way across (a ruled bar) is no line of writing.
    rows[rows > 0.5 * region.shape[1]] = 0.0
    if not rows.any():
        return []

    # Lines are the peaks of how much ink each row holds, smoothed at the
    # scale of the text's own line spacing: the vowel and tone marks above
    # and below a line blend into its peak instead of standing alone, two
    # handwritten lines that touch still make two peaks with a dip between,
    # and a short line of one word makes a (small) peak of its own.
    pitch = _line_pitch(rows, height, ink)
    cuts = _cuts(rows, 0, len(rows), pitch)
    if cuts is None:
        return []
    # One spacing for the whole stretch can be too coarse where line heights
    # differ (a large greeting over tightly packed lines): a band far taller
    # than the others is split again at its own scale.
    heights = [b - a for a, b in zip(cuts, cuts[1:])]
    usual = float(np.median(heights))
    refined = [cuts[0]]
    for a, b in zip(cuts, cuts[1:]):
        if b - a > 1.7 * usual and len(heights) > 1:
            inner = _cuts(rows, a, b, (b - a) / round((b - a) / usual))
            refined += (inner[1:] if inner else [b])
        else:
            refined.append(b)
    cuts = refined

    max_gap = max(4, int(_MAX_WORD_GAP * width))
    body_gap = max(max_gap, int(_BODY_GAP * width))
    least = max(1.0, 0.002 * region.shape[1])
    lines = []
    for band_top, band_bottom in zip(cuts, cuts[1:]):
        inked = np.where(rows[band_top:band_bottom] >= least)[0]
        if len(inked) == 0:
            continue
        a, b = _trim_apart(ink, rows, band_top + inked, pitch)
        if b - a < 0.2 * pitch:
            continue  # thinner than any line of text: a rule, a scanner edge
        # Only lines of this block: the margin above may reach a neighbour's.
        centre = y0 + (a + b) / 2
        if not top - my / 2 <= centre <= bottom + my / 2:
            continue
        column_ink = ink[a:b].sum(axis=0)
        if not column_ink.any():
            continue
        # The line's writing - wide gaps between words included, a stray
        # tick or speck well apart from it left out - then followed sideways
        # across the page, over gaps between words, until real blank space
        # (a margin, a column gap): the model's box can be narrower than its text.
        body_left, body_right = _body(column_ink, body_gap)
        row_ink = _writing(gray[y0 + a:y0 + b] <= threshold, width).any(axis=0)
        line_left, line_right = x0 + body_left, x0 + body_right
        line_left = _extend(row_ink, line_left, -1, max_gap)
        line_right = _extend(row_ink, line_right - 1, 1, max_gap) + 1
        lines.append((line_left, y0 + a, line_right, y0 + b))
    return lines


def _trim_apart(ink: np.ndarray, rows: np.ndarray, inked: np.ndarray, pitch: float) -> tuple[int, int]:
    """(top, bottom) of a line's band, its inked rows `inked`, without a
    small item that blank rows set apart above or below it: a narrow one (a
    page number just over the first line) or a thin one (a scan's hairline
    edge). (A line's own vowel and tone marks spread as wide as the line,
    and stand as tall as a mark - they stay.)"""
    a, b = int(inked[0]), int(inked[-1]) + 1
    gaps = [n for n in range(1, len(inked)) if inked[n] - inked[n - 1] > max(2, 0.15 * pitch)]
    if not gaps:
        return a, b
    total = float(rows[a:b].sum())

    def extent(top_, bottom_):
        cols = np.where(ink[top_:bottom_].sum(axis=0) > 0)[0]
        return (cols[-1] - cols[0] + 1) if len(cols) else 0

    def stray(part, rest):
        # Little ink, and narrow (a page number) or thin (a scan's edge).
        return rows[part[0]:part[1]].sum() < 0.1 * total and (
            extent(*part) < 0.3 * extent(*rest) or part[1] - part[0] < 0.2 * pitch)

    first, last = gaps[0], gaps[-1]
    if stray((a, int(inked[first - 1]) + 1), (int(inked[first]), b)):
        a = int(inked[first])
    if stray((int(inked[last]), b), (a, int(inked[last - 1]) + 1)):
        b = int(inked[last - 1]) + 1
    return a, b


# Gaps between words in justified print can be wide: within a line, writing
# this far apart still counts as one line's (a stray speck further off doesn't).
_BODY_GAP = 0.08  # of the page's width


# Dark areas at least this thick (of the page's width) are no pen or print
# stroke: a scanner's dark border, a black bar, a photo's shadows.
_SOLID = 0.008


def _writing(dark: np.ndarray, page_width: int) -> np.ndarray:
    """`dark` (a boolean ink mask) without its large solid areas."""
    size = max(3, int(_SOLID * page_width))
    solid = cv2.morphologyEx(dark.astype(np.uint8), cv2.MORPH_OPEN, np.ones((size, size), np.uint8))
    return dark & (solid == 0)


def _cuts(rows: np.ndarray, start: int, end: int, pitch: float) -> list | None:
    """Row positions dividing rows[start:end] into lines: [start, ...dips
    between neighbouring peaks..., end], or None when there's no peak."""
    smooth = _smoothed(rows[start:end], 0.22 * pitch)
    if not smooth.any():
        return None
    floor = 0.02 * float(smooth.max())
    peaks = [y for y in range(1, len(smooth) - 1)
             if smooth[y] >= floor and smooth[y] >= smooth[y - 1] and smooth[y] > smooth[y + 1]]
    peaks = _spaced_peaks(peaks, smooth, 0.55 * pitch)
    if not peaks:
        return None
    return [start] + [start + a + int(np.argmin(smooth[a:b])) for a, b in zip(peaks, peaks[1:])] + [end]


def _line_pitch(rows: np.ndarray, page_height: int, ink: np.ndarray | None = None) -> float:
    """The text's line spacing in rows: the lag at which the ink profile
    best repeats itself, looked for between 1.5% and 10% of the page - but
    no more than _LETTER_PITCH times the letters' own height: where it
    repeats better every second line (a large greeting over tightly packed
    handwriting), the letters' size still gives the real spacing."""
    repeat_pitch = _repeat_pitch(rows, page_height)
    letters = _letter_height(ink) if ink is not None else None
    if letters and repeat_pitch > 1.6 * _LETTER_PITCH * letters:
        return _LETTER_PITCH * letters
    return repeat_pitch


# Lines of text sit about this many letter-heights apart (letter = the median
# size of the separate marks of ink: a Thai consonant, a word in cursive).
_LETTER_PITCH = 2.4


def _letter_height(ink: np.ndarray) -> float | None:
    count, _, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
    heights = [h for _, _, _, h, area in stats[1:count] if area >= 8 and h >= 3]
    return float(np.median(heights)) if len(heights) >= 5 else None


def _repeat_pitch(rows: np.ndarray, page_height: int) -> float:
    """The lag at which the ink profile best repeats itself, between 1.5%
    and 10% of the page."""
    x = rows - rows.mean()
    low = max(2, int(0.015 * page_height))
    high = min(len(x) - 1, int(0.10 * page_height))
    if high <= low:
        return float(max(low, len(x) // 2))
    repeat = np.array([float(np.dot(x[:-lag], x[lag:])) / (len(x) - lag) for lag in range(low, high)])
    # The first strong repeat, not the strongest: with uneven spacing (a
    # blank gap mid-slip) every second line can line up better than the next.
    best = float(repeat.max())
    for n in range(1, len(repeat) - 1):
        if repeat[n] >= repeat[n - 1] and repeat[n] >= repeat[n + 1] and repeat[n] >= 0.6 * best:
            return float(low + n)
    return float(low + int(np.argmax(repeat)))


def _smoothed(values: np.ndarray, sigma: float) -> np.ndarray:
    sigma = max(1.0, sigma)
    radius = int(3 * sigma)
    kernel = np.exp(-0.5 * (np.arange(-radius, radius + 1) / sigma) ** 2)
    return np.convolve(values, kernel / kernel.sum(), mode="same")


def _spaced_peaks(peaks: list, smooth: np.ndarray, min_distance: float) -> list:
    """Peaks at least `min_distance` apart, the stronger kept where two are
    closer - and each one standing clear of the dip beside it."""
    kept = []
    for y in sorted(peaks, key=lambda y: -smooth[y]):
        if all(abs(y - other) >= min_distance for other in kept):
            kept.append(y)
    kept.sort()
    clear = []
    for n, y in enumerate(kept):
        neighbours = [kept[n - 1]] if n > 0 else []
        neighbours += [kept[n + 1]] if n + 1 < len(kept) else []
        dips = [float(smooth[min(y, o):max(y, o) + 1].min()) for o in neighbours]
        # A faint peak (a page number, one short word) must stand apart from
        # each neighbour by near-blank rows; a strong one, by a real dip.
        faint = smooth[y] < 0.15 * float(smooth.max())
        if not dips or (max(dips) if faint else min(dips)) <= (0.5 if faint else 0.8) * smooth[y]:
            clear.append(y)
    return clear


def _body(column_ink: np.ndarray, max_gap: int) -> tuple[int, int]:
    """(left, right) of the writing across a line: inked columns grouped
    wherever they're no more than `max_gap` apart, leaving out a group too
    small to be text (a stray tick or speck - wide gaps between words keep
    their words)."""
    cols = np.where(column_ink > 0)[0]
    groups, start = [], 0
    for n in range(1, len(cols) + 1):
        if n == len(cols) or cols[n] - cols[n - 1] > max_gap:
            groups.append((int(cols[start]), int(cols[n - 1]) + 1))
            start = n
    total = float(column_ink.sum())
    kept = [g for g in groups if column_ink[g[0]:g[1]].sum() >= 0.05 * total] or groups
    return kept[0][0], kept[-1][1]


# The widest blank a line may cross when following it sideways (a gap between
# words); anything wider ends it.
_MAX_WORD_GAP = 0.03  # of the page's width


def _extend(row_ink: np.ndarray, edge: int, step: int, max_gap: int) -> int:
    """From `edge`, the furthest inked column in direction `step` reachable
    without crossing more than `max_gap` blank columns."""
    furthest, blank, x = edge, 0, edge + step
    while 0 <= x < len(row_ink) and blank <= max_gap:
        if row_ink[x]:
            furthest, blank = x, 0
        else:
            blank += 1
        x += step
    return furthest


def line_for_span(lines: list, start: float, end: float) -> list:
    """The lines a stretch of the block's text most likely sits on. `start`
    and `end` are where it falls in the text as fractions (0-1); the text is
    shared out over the lines in proportion to how much each line holds
    (its width - a short last line holds less)."""
    if not lines:
        return []
    # Sharing text out by width is close, not exact: a stretch within a
    # sixth or so of a line of a line break takes in the line across it too,
    # rather than outlining the wrong one (a word can also be split there).
    reach = 0.15 / len(lines)
    start, end = start - reach, end + reach
    widths = [max(1e-6, line[2] - line[0]) for line in lines]  # pixels or page fractions
    total = float(sum(widths))
    covering, edge = [], 0.0
    for line, line_width in zip(lines, widths):
        low, edge = edge, edge + line_width / total
        if low < end and edge > start:
            covering.append(line)
    return covering or [lines[-1]]


# A gap between two lines wider than this many typical line pitches ends the
# run of text being followed (a blank band, the page's margin).
_MAX_PITCHES = 1.6


def _text_column(gray, boxes, skip_px) -> list:
    """The lines of the page's text the blocks' boxes point at: every line in
    the column the boxes span whose middle is inside their overall area, then
    followed up and down past it while lines keep coming at their usual
    spacing - a box can stop short of its paragraph's first or last lines.
    Lines inside `skip_px` (photos, unread handwriting) are left out."""
    height = gray.shape[0]
    left, right = min(b[0] for b in boxes), max(b[2] for b in boxes)
    top, bottom = min(b[1] for b in boxes), max(b[3] for b in boxes)

    def skipped(line):
        cx, cy = (line[0] + line[2]) / 2, (line[1] + line[3]) / 2
        return any(s[0] <= cx <= s[2] and s[1] <= cy <= s[3] for s in skip_px if s)

    # Lines are measured stretch by stretch - the column cut at clear blank
    # bands (between two slips, say) - so each stretch's own line heights
    # decide what a line is, and no box edge ever cuts through one.
    column = []
    for start, end in _stretches(gray, left, right):
        column += find_lines(gray, (left, start, right, end))
    column = sorted((line for line in column if not skipped(line)), key=lambda line: line[1])
    inside = [n for n, line in enumerate(column) if top <= (line[1] + line[3]) / 2 <= bottom]
    if not inside:
        return []
    first, last = inside[0], inside[-1]
    pitches = [column[n + 1][1] - column[n][1] for n in range(first, last)]
    pitch = float(np.median(pitches)) if pitches else 2.0 * (column[first][3] - column[first][1])
    while first > 0 and column[first][1] - column[first - 1][1] <= _MAX_PITCHES * pitch:
        first -= 1
    while last < len(column) - 1 and column[last + 1][1] - column[last][1] <= _MAX_PITCHES * pitch:
        last += 1
    return column[first:last + 1]


# A blank band at least this tall (of the page's height) separates two
# stretches of text measured on their own.
_STRETCH_GAP = 0.025


def _stretches(gray, left, right) -> list[tuple[int, int]]:
    """(top, bottom) of each stretch of inked rows in the column between
    `left` and `right`, split at blank bands of _STRETCH_GAP or more."""
    height, width = gray.shape[:2]
    column = gray[:, max(0, left):min(width, right)]
    if column.size == 0:
        return []
    threshold = _ink_threshold(column)
    if threshold is None:
        return []
    inked = (column <= threshold).sum(axis=1) > max(2, int(0.004 * column.shape[1]))
    gap = max(1, int(_STRETCH_GAP * height))
    stretches, start, blank = [], None, 0
    for y, on in enumerate(inked):
        if on:
            if start is None:
                start = y
            blank = 0
        elif start is not None:
            blank += 1
            if blank >= gap:
                stretches.append((start, y - blank + 1))
                start, blank = None, 0
    if start is not None:
        stretches.append((start, len(inked) - blank))
    return stretches


def lines_per_block(gray: np.ndarray, boxes_px: list, text_lengths: list[int], skip_px=()) -> list[list]:
    """The lines of each block of text on a page, the blocks in the model's
    reading order (`boxes_px`: its box for each, `text_lengths`: how much
    text it read there).

    A model's boxes are only roughly where its text is - one was seen
    starting at the top of the page for a paragraph halfway down, others sit
    a line low - so a block's lines aren't simply the ones inside its box.
    Every line in the page's text area is shared out instead, top to
    bottom, each block taking the run of lines its share of the text fills,
    with lines inside its own box preferred. Lines inside `skip_px` (photos,
    handwriting nothing was read from) belong to no block. When text stands
    side by side (columns) there is no single top-to-bottom order, so only
    lines two blocks both claim are shared (see share_out)."""
    present = [box for box in boxes_px if box]
    if not present:
        return [[] for _ in boxes_px]
    pool = _text_column(gray, present, skip_px)
    if not pool:
        return [[] for _ in boxes_px]
    if _side_by_side(pool):
        return share_out([find_lines(gray, box) if box else [] for box in boxes_px], text_lengths)
    # How far each line is from each block's box, in line pitches (0 inside
    # it, at most 1): the boxes are rough - one a few pixels off its line is
    # still that line's - so this only breaks ties between shares of the text.
    pitches = [b[1] - a[1] for a, b in zip(pool, pool[1:])]
    pitch = float(np.median(pitches)) if pitches else float(pool[0][3] - pool[0][1])
    penalties = [[_distance(line, box, pitch) for line in pool] for box in boxes_px]
    return _segment(pool, text_lengths, penalties, allow_empty=True)


def _distance(line, box, pitch) -> float:
    """How far `line`'s middle is outside `box` vertically, in pitches (0-1);
    1 for no box, or no overlap across."""
    if not box or min(line[2], box[2]) <= max(line[0], box[0]):
        return 1.0
    middle = (line[1] + line[3]) / 2
    outside = max(box[1] - middle, middle - box[3], 0.0)
    return min(1.0, outside / max(1.0, pitch))


def share_out(candidates: list[list], text_lengths: list[int]) -> list[list]:
    """Each block's own lines, where the model's boxes overlapped.

    `candidates[i]`: the lines found inside block i's box (find_lines), the
    blocks in the model's reading order; `text_lengths[i]`: how much text it
    read there. A model's box can take in the paragraph before or after
    (seen with GPT-6.2 Sol: a paragraph's box starting at the top of the
    page), and every line in it would be counted as that paragraph's - a
    doubtful word then lands on the wrong line. So a line claimed by more
    than one block goes to exactly one: neighbouring blocks share their lines
    out top to bottom, in reading order, each taking the run of lines its
    share of the text fills, the model's boxes breaking ties. Blocks whose
    lines nobody else claims keep them as found."""
    pool, owners = [], []  # each distinct line, and which blocks found it
    for i, lines in enumerate(candidates):
        for line in lines:
            k = next((k for k, seen in enumerate(pool) if _same_line(seen, line)), None)
            if k is None:
                pool.append(tuple(line))
                owners.append({i})
            else:
                pool[k] = (min(pool[k][0], line[0]), min(pool[k][1], line[1]),
                           max(pool[k][2], line[2]), max(pool[k][3], line[3]))
                owners[k].add(i)

    # Blocks that claim a line in common, linked through any chain of them.
    group_of = list(range(len(candidates)))

    def root(i):
        while group_of[i] != i:
            i = group_of[i]
        return i

    for claimants in owners:
        first, *rest = sorted(claimants)
        for other in rest:
            group_of[root(other)] = root(first)

    result = [list(lines) for lines in candidates]
    for group in {root(i) for i in range(len(candidates))}:
        blocks = [i for i in range(len(candidates)) if root(i) == group]
        if len(blocks) < 2:
            continue
        shared = sorted((k for k, claimants in enumerate(owners) if claimants & set(blocks)),
                        key=lambda k: pool[k][1])
        lines = [pool[k] for k in shared]
        if len(lines) < len(blocks) or _side_by_side(lines):
            continue  # too few lines to go round, or columns: no top-to-bottom order to follow
        penalties = [[0.0 if block in owners[k] else 1.0 for k in shared] for block in blocks]
        runs = _segment(lines, [text_lengths[block] for block in blocks], penalties)
        for block, run in zip(blocks, runs):
            result[block] = run
    return result


def _same_line(a, b) -> bool:
    """Two finds of one line: most of the shorter one's height overlaps."""
    overlap = min(a[3], b[3]) - max(a[1], b[1])
    across = min(a[2], b[2]) - max(a[0], b[0])
    return across > 0 and overlap >= 0.5 * min(a[3] - a[1], b[3] - b[1])


def _side_by_side(lines) -> bool:
    """Any two lines level with each other (columns) - top-to-bottom order
    would mix them."""
    for i, a in enumerate(lines):
        for b in lines[i + 1:]:
            level = min(a[3], b[3]) - max(a[1], b[1]) > 0.5 * min(a[3] - a[1], b[3] - b[1])
            if level and (a[2] <= b[0] or b[2] <= a[0]):
                return True
    return False


# How much a line counts for the block whose box it was found in, when lines
# are shared out (against a block's share of the text, 0-1).
_BOX_HINT = 2.0


def _segment(lines, lengths, penalties, allow_empty=False) -> list[list]:
    """Consecutive runs of `lines` (top to bottom), one per block in order,
    each at least one line (or none, with `allow_empty` - a page number the
    line finder dropped as a speck keeps the model's box), best matching
    each block's share of the text (by line width), with lines from a
    block's own box preferred (`penalties[block][line]`: 0 inside it, up to 1
    far from it)."""
    n, m = len(lines), len(lengths)
    least = 0 if allow_empty else 1
    if n < least * m:
        return [[] for _ in range(m)]
    widths = [max(1e-6, line[2] - line[0]) for line in lines]
    total_width = float(sum(widths))
    total_text = float(sum(max(1, length) for length in lengths))
    upto = [0.0]
    for line_width in widths:
        upto.append(upto[-1] + line_width)

    def cost(block, first, last):  # block takes lines first..last-1
        share = (upto[last] - upto[first]) / total_width
        text_share = max(1, lengths[block]) / total_text
        if first == last and any(p < 0.5 for p in penalties[block]):
            # No line for a block that has one right at its box: dearer than
            # its share alone (a one-line heading would otherwise lose its
            # line on a near-tie), scaled so a one-character page number the
            # line finder folded into the next line can still go without.
            return text_share + min(0.1, 2 * text_share)
        outside = sum(penalties[block][n_] for n_ in range(first, last))
        return abs(share - text_share) + _BOX_HINT * outside / n

    best = {(0, 0): (0.0, None)}
    for block in range(m):
        for last in range(least * (block + 1), n - least * (m - block - 1) + 1):
            options = [(best[(block, first)][0] + cost(block, first, last), first)
                       for first in range(least * block, last - least + 1) if (block, first) in best]
            if options:
                best[(block + 1, last)] = min(options)
    runs, last = [], n
    for block in range(m, 0, -1):
        first = best[(block, last)][1]
        runs.append(list(lines[first:last]))
        last = first
    return runs[::-1]


def union(boxes: list, pad: int, height: int, width: int) -> tuple | None:
    """The box around `boxes`, `pad` pixels further out (kept on the page),
    so an outline drawn on it stays clear of the letters."""
    if not boxes:
        return None
    return (max(0, min(b[0] for b in boxes) - pad), max(0, min(b[1] for b in boxes) - pad),
            min(width, max(b[2] for b in boxes) + pad), min(height, max(b[3] for b in boxes) + pad))
