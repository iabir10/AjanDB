"""word_boxes: a doubtful phrase outlined exactly where it is on the scan -
its own words, on each line it runs over - from Tesseract's letters lined
up against the model's reading."""
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

import make_test_pdf
from pipeline import word_boxes

needs_tesseract = pytest.mark.skipif(not word_boxes._tesseract_ready(), reason="Tesseract isn't installed")


def _page(lines, size=30):
    """A white page with each of `lines` printed on a line of its own.
    Returns (gray image, {word: [its ink's (left, top, right, bottom)]},
    each line's box)."""
    img = Image.new("L", (1300, 160 + 75 * len(lines)), 255)
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(f"{make_test_pdf.DEFAULT_FONT_DIR}/NotoSans-Regular.ttf", size)
    words, line_boxes = {}, []
    for n, line in enumerate(lines):
        x, y = 80, 80 + 75 * n
        drawn = []
        for word in line.split(" "):
            room = tuple(int(round(v)) for v in draw.textbbox((x, y), word, font=font))
            draw.text((x, y), word, font=font, fill=0)
            # Its ink, tight: the box PIL gives takes in the space after it.
            rows, columns = np.nonzero(np.array(img)[room[1]:room[3] + 1, room[0]:room[2] + 1] < 128)
            box = (room[0] + int(columns.min()), room[1] + int(rows.min()),
                   room[0] + int(columns.max()) + 1, room[1] + int(rows.max()) + 1)
            words.setdefault(word, []).append(box)
            drawn.append(box)
            x = room[2] + draw.textlength(" ", font=font)
        # As text_lines finds a line on a real page: just around its ink.
        line_boxes.append((min(b[0] for b in drawn), min(b[1] for b in drawn),
                           max(b[2] for b in drawn), max(b[3] for b in drawn)))
    return np.array(img), words, line_boxes


def _locate(page, text, phrases):
    gray, _, lines = page
    return word_boxes.locate(gray, [(lines, text, phrases)])[0]


def _between(value, low, high):
    return low - 1 <= value <= high + 1  # a pixel either way: an edge right at a letter


LINES = ["The quick brown fox jumps over", "the lazy dog by the river bank"]
TEXT = " ".join(LINES)


@needs_tesseract
def test_a_doubtful_phrase_is_outlined_around_just_its_words():
    page = _page(LINES)
    words = page[1]
    [(left, top, right, bottom)] = _locate(page, TEXT, ["brown fox"])[0]
    assert _between(left, words["quick"][0][2], words["brown"][0][0])  # in the space before "brown"
    assert _between(right, words["fox"][0][2], words["jumps"][0][0])  # and the one after "fox"
    assert top <= words["brown"][0][1] and bottom >= words["brown"][0][3]  # its line, letters and all
    assert bottom < words["lazy"][0][1]  # not the next line


@needs_tesseract
def test_a_phrase_running_on_to_the_next_line_is_outlined_on_each_line():
    """Not one box over both lines' full width (a tester's report): the end
    of the first line and the start of the next."""
    page = _page(LINES)
    words = page[1]
    first, second = _locate(page, TEXT, ["jumps over the lazy"])[0]
    assert _between(first[0], words["fox"][0][2], words["jumps"][0][0])
    assert first[2] >= words["over"][0][2] - 1 and first[3] < words["lazy"][0][1]
    assert second[0] <= words["the"][1][0] + 1 and second[1] > words["over"][0][3] - 5
    assert _between(second[2], words["lazy"][0][2], words["dog"][0][0])


@needs_tesseract
def test_a_smudge_the_model_couldnt_read_is_outlined_between_the_words_either_side():
    page = _page(LINES)
    gray, words = page[0], page[1]
    left, top, right, bottom = words["fox"][0]
    rng = np.random.default_rng(1)
    gray[top - 4:bottom + 4, left - 4:right + 4] = rng.integers(120, 200, (bottom - top + 8, right - left + 8))
    text = TEXT.replace("fox", "[illegible]")
    [(x0, _, x1, _)] = _locate(page, text, ["[illegible]"])[0]
    assert _between(x0, words["brown"][0][2], left)
    assert _between(x1, right, words["jumps"][0][0])


@needs_tesseract
def test_a_reading_that_doesnt_match_the_page_places_nothing():
    """Handwriting Tesseract can't read: the readings don't agree, so the
    caller keeps its whole-line outline rather than a guess."""
    assert _locate(_page(LINES), "Nothing like what is printed on this page at all", ["printed"]) == [None]


@needs_tesseract
def test_a_phrase_not_in_the_text_or_a_block_with_no_lines_places_nothing():
    page = _page(LINES)
    assert _locate(page, TEXT, ["not there", ""]) == [None, None]
    assert word_boxes.locate(page[0], [([], TEXT, ["brown fox"])]) == [[None]]


def test_without_tesseract_nothing_is_placed(monkeypatch):
    monkeypatch.setattr(word_boxes, "_installed_languages", lambda: frozenset())
    assert _locate(_page(LINES), TEXT, ["brown fox"]) == [None]


def test_the_models_text_is_lined_up_letter_by_letter_as_tesseract_spells_it():
    letters, at = word_boxes._letters("ทำ [อ่านไม่ออก] แม่ ๑2")
    # "ำ" and "แ" as two marks each, a placeholder as one letter that matches
    # nothing, no spaces, Thai digits as 0-9.
    assert letters == "ทํา" + word_boxes._UNREAD + "เเม่" + "12"
    assert at == [0, 1, 1, 3, 16, 16, 17, 18, 20, 21]


def test_three_letters_agreeing_far_off_on_a_neighbouring_line_are_dropped():
    # (model start, reading start, length): the first run matched by chance
    # on the line before the block, 40 letters before the rest.
    runs = [(0, 2, 3), (5, 45, 30), (36, 76, 12), (50, 88, 1)]
    assert word_boxes._trusted_runs(runs) == [(5, 45, 30), (36, 76, 12)]
    assert word_boxes._trusted_runs([(0, 0, 3), (4, 4, 20)]) == [(0, 0, 3), (4, 4, 20)]  # in step: kept
