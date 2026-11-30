"""
Rebuilds paragraphs from OCR'd lines.

Tesseract (ocr.py) reports a scanned page as separate lines, and the pipeline
used to keep every line as a paragraph of its own - a page of four
paragraphs came out as thirty one-line ones. This puts the lines back
together the way a reader sees them, from layout alone (plain geometry, no
model):

- paragraph_starts() decides where a new paragraph begins, from each line's
  bounding box: an indented first line (the usual mark in printed Thai and
  English books), a visibly larger gap than the page's normal line spacing,
  or a previous line that stopped well short of the right margin (the last
  line of the paragraph before). A line further up the page than the last
  one - the next column - also starts one.
- join_lines() turns one paragraph's lines into continuous text: a hyphen
  that only split a word across two lines is dropped ("ธรรม-" + "เทศนา" ->
  "ธรรมเทศนา"), two Thai lines meet without a space (Thai doesn't put a space
  where a phrase simply wraps), and anything else is joined with a space.

Heuristics, so not perfect: ragged-right text can be split a little too
often, and a paragraph whose first line isn't indented and that follows a
full-width line with no extra gap can't be told apart from a continuation.
Either way the reviewer sees and can fix it - and it's far closer to the page
than one paragraph per line.
"""
from statistics import median

# A first line indented by more than this many line-heights past the page's
# usual left edge (and past the line above) starts a paragraph.
INDENT_LINE_HEIGHTS = 0.8
# A gap this many line-heights larger than the page's usual gap between
# lines starts a paragraph.
GAP_LINE_HEIGHTS = 0.6
# A line ending more than this fraction of the text width short of the
# right margin was the last line of its paragraph.
SHORT_LINE_FRACTION = 0.15


def _is_thai(ch: str) -> bool:
    return "฀" <= ch <= "๿"


def paragraph_starts(bboxes: list[tuple]) -> list[bool]:
    """For lines in reading order, each given as (left, top, right, bottom)
    in pixels, returns whether each one starts a new paragraph. The first
    line always does."""
    n = len(bboxes)
    if n == 0:
        return []
    lefts = [b[0] for b in bboxes]
    rights = [b[2] for b in bboxes]
    heights = [max(1, b[3] - b[1]) for b in bboxes]
    line_height = median(heights)
    usual_left = median(lefts)
    # Most lines of a printed page run to the right margin; the short last
    # lines of paragraphs are the minority, so the upper quartile finds it.
    right_margin = sorted(rights)[min(n - 1, (3 * n) // 4)]
    width = max(right_margin - usual_left, line_height)
    gaps = [max(0, bboxes[i][1] - bboxes[i - 1][3]) for i in range(1, n)]
    usual_gap = median(gaps) if gaps else 0

    starts = [True]
    for i in range(1, n):
        prev, line = bboxes[i - 1], bboxes[i]
        gap = line[1] - prev[3]
        new_column = line[1] < prev[1] - 0.5 * line_height
        indented = (line[0] - usual_left > INDENT_LINE_HEIGHTS * line_height
                    and line[0] - prev[0] > INDENT_LINE_HEIGHTS * line_height)
        big_gap = gap > usual_gap + GAP_LINE_HEIGHTS * line_height
        prev_short = prev[2] < right_margin - SHORT_LINE_FRACTION * width
        starts.append(new_column or indented or big_gap or prev_short)
    return starts


def join_lines(texts: list[str]) -> tuple[str, list[str]]:
    """Joins one paragraph's lines into continuous text. Returns
    (paragraph, pieces) where pieces[i] is the exact text line i contributes
    - its own text, minus a word-splitting hyphen at its end - so each piece
    is a substring of the paragraph (the per-line confidence spans rely on
    that). Empty lines contribute an empty piece."""
    pieces = [(t or "").strip() for t in texts]
    joined = ""
    for i, piece in enumerate(pieces):
        if not piece:
            continue
        if not joined:
            joined = piece
            continue
        prev_piece_index = max(j for j in range(i) if pieces[j])
        end, start = joined[-1], piece[0]
        if (end == "-" and len(joined) > 1 and (_is_thai(joined[-2]) or joined[-2].isalpha())
                and (_is_thai(start) or start.islower())):
            # The hyphen only split a word across the line break.
            joined = joined[:-1] + piece
            pieces[prev_piece_index] = pieces[prev_piece_index][:-1]
        elif _is_thai(end) and _is_thai(start):
            joined += piece
        else:
            joined += " " + piece
    return joined, pieces
