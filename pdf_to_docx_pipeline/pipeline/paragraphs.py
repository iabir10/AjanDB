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
import unicodedata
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
# reflow(): a paragraph's lines are wrapped prose - to be joined back up for
# the book - when every line but the last fills at least this share of a
# full line; shorter lines (verse, a chant, a list) keep their breaks.
WRAPPED_SHARE = 0.7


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
    that). Empty lines contribute an empty piece.

    Where two lines meet:
      - a line that ends with a space (the vision models are asked to leave
        one where the break fell between two phrases - vision_ocr.PROMPT)
        gets one: Thai puts a space between phrases, which a line's end
        hides on the page;
      - a hyphen between two Thai letters only split a word: it goes;
      - a hyphen after a Latin letter stays - "well-known" is a word too,
        and dropping a real hyphen is worse than keeping a split's;
      - two Thai lines otherwise meet without a space (a Thai phrase simply
        wraps); anything else gets one."""
    spaced = [bool((t or "").strip()) and (t or "") != (t or "").rstrip() for t in texts]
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
        if spaced[prev_piece_index]:
            joined += " " + piece
        elif end == "-" and len(joined) > 1 and _is_thai(joined[-2]) and _is_thai(start):
            # The hyphen only split a Thai word across the line break.
            joined = joined[:-1] + piece
            pieces[prev_piece_index] = pieces[prev_piece_index][:-1]
        elif end == "-" and len(joined) > 1 and joined[-2].isalpha() and start.isalpha():
            joined += piece  # "well-" + "known"
        elif _is_thai(end) and _is_thai(start):
            joined += piece
        else:
            joined += " " + piece
    return joined, pieces


def keep_lines(texts: list[str]) -> tuple[str, list[str]]:
    """One paragraph's lines kept as the page prints them, a "\n" between
    each - for checking beside the scan, where line N of the text is line N
    of the page (a hyphen at a line's end stays, as printed). Returns
    (paragraph, pieces) like join_lines: pieces[i] is line i's own text, a
    substring of the paragraph."""
    pieces = [(t or "").strip() for t in texts]
    return "\n".join(p for p in pieces if p), pieces


def _is_mark(ch: str) -> bool:
    # A vowel or tone mark set above or below the letter before it.
    return unicodedata.category(ch) == "Mn"


def line_width(line: str) -> int:
    """How much of a line a piece of text takes: its characters, not
    counting the Thai vowel and tone marks that sit above or below a letter."""
    return sum(1 for ch in line if not _is_mark(ch))


def full_line_width(lines: list[str]) -> float:
    """About how much a full line holds, from a book's (or a page's) lines:
    most printed lines run to the margin, so a high percentile of their
    widths is a full one. 0 with no lines."""
    widths = sorted(line_width(line) for line in lines if line.strip())
    if not widths:
        return 0
    return widths[int(0.8 * (len(widths) - 1))]


def reflow_items(doc_items: list[dict]) -> list[dict]:
    """Every text item's printed lines joined back into paragraphs (reflow),
    each judged against the whole document's full line width - for writing
    a book (.docx) from items that kept the page's lines."""
    texts = [item for item in doc_items if item.get("kind") == "text" and item.get("text")]
    full = full_line_width([line for item in texts for line in item["text"].split("\n")])
    for item in texts:
        item["text"] = reflow(item["text"], full)
    return doc_items


def reflow(text: str, full: float | None = None) -> str:
    """One paragraph's printed lines (keep_lines) joined back into flowing
    text - the form a book needs - when they're wrapped prose: every line but
    the last fills at least WRAPPED_SHARE of `full` (how much a full line of
    this book holds - see full_line_width; by default the paragraph's own
    longest line). Lines that stop well short of that - verse, a chant, a
    list, an address - keep their breaks. Thai lines are joined without a
    space and a word split by a hyphen is put back together (see join_lines)."""
    raw = [line for line in (text or "").split("\n") if line.strip()]  # a line's end space counts (join_lines)
    lines = [line.strip() for line in raw]
    if len(lines) < 2:
        return "\n".join(lines)
    full = full or max(line_width(line) for line in lines)
    if all(line_width(line) >= WRAPPED_SHARE * full for line in lines[:-1]):
        return join_lines(raw)[0]
    return "\n".join(lines)
