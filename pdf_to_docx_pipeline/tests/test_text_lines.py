"""text_lines: each line of a block found from the ink, so a doubtful word is
outlined on its own line - not the model's rough paragraph box."""
import cv2
import numpy as np

from pipeline import text_lines


def _page(lines=6, back_page=False):
    """A white page with `lines` lines of dark 'text' (words of blocks with a
    thin strip of marks above each), optionally the pale back page showing
    through between them. Returns (gray image, [(top, bottom) per line])."""
    page = np.full((1400, 1000), 250, np.uint8)
    if back_page:
        page[100:1300:30, 100:900] = 205  # mirrored text from the other side: pale grey
    rows = []
    for i in range(lines):
        top = 200 + i * 90
        for x in range(150, 820, 70):  # words
            page[top + 14:top + 44, x:x + 55] = 20
            page[top:top + 6, x + 10:x + 20] = 20  # a vowel mark above, apart from the word
        rows.append((top, top + 44))
    return page, rows


def test_finds_every_line_even_from_a_rough_narrow_box():
    page, rows = _page()
    # The model's box: too narrow, starting below the first line's marks.
    lines = text_lines.find_lines(page, (300, 210, 600, 700))
    assert len(lines) == len(rows)
    for (left, top, right, bottom), (row_top, row_bottom) in zip(lines, rows):
        assert top <= row_top + 1 and bottom >= row_bottom - 1  # marks included, not a line of their own
        assert left <= 151 and right >= 819  # followed sideways to the text's own ends


def test_the_back_page_showing_through_is_not_text():
    page, rows = _page(back_page=True)
    assert len(text_lines.find_lines(page, (150, 190, 830, 760))) == len(rows)


def test_touching_handwritten_lines_are_split():
    page = np.full((900, 900), 250, np.uint8)
    for top in (100, 260, 340, 500):  # four lines of 'writing'; the middle two touch
        page[top + 20:top + 60, 100:800:12] = 30
    page[300:390, 100:800:40] = 30  # strokes running from one line into the next
    lines = text_lines.find_lines(page, (90, 90, 810, 570))
    assert len(lines) == 4
    assert lines[1][3] <= lines[2][1] + 1  # split between the touching pair, not overlapping


def test_a_blank_region_has_no_lines():
    assert text_lines.find_lines(np.full((500, 500), 250, np.uint8), (50, 50, 450, 450)) == []
    assert text_lines.find_lines(None, (0, 0, 10, 10)) == []


def test_a_stretch_of_text_is_placed_on_its_line_by_where_it_comes():
    lines = [(0, 0, 100, 10), (0, 20, 100, 30), (0, 40, 50, 50)]  # the last line is half as long
    assert text_lines.line_for_span(lines, 0.0, 0.1) == [lines[0]]
    assert text_lines.line_for_span(lines, 0.5, 0.55) == [lines[1]]
    assert text_lines.line_for_span(lines, 0.9, 1.0) == [lines[2]]
    # Right at a line break: both lines, rather than guessing the wrong one.
    assert text_lines.line_for_span(lines, 0.38, 0.42) == lines[:2]
    assert text_lines.line_for_span([], 0.1, 0.2) == []


def _written_page(lines, ink=20, size=(1400, 1000)):
    """A page of 'handwriting': for each (top, left, right) a line of word
    blobs 36 rows tall, each word with a mark floating above it."""
    page = np.full(size, 250, np.uint8)
    for top, left, right in lines:
        for x in range(left, right - 40, 60):
            page[top + 12:top + 48, x:x + 45] = ink
            page[top:top + 5, x + 15:x + 25] = ink
    return page


def test_overlapping_model_boxes_still_give_each_paragraph_its_own_lines():
    """Seen with GPT-6.2 Sol: the second paragraph's box started at the top
    of the page, over the first paragraph too. Lines are shared out by the
    blocks' order and how much text each holds, so the first paragraph's
    lines stay its own."""
    rows = [(200 + 80 * i, 150, 850) for i in range(10)]
    page = _written_page(rows)
    first, second = text_lines.lines_per_block(
        page, [(150, 190, 850, 500), (150, 190, 850, 1000)], [400, 600])
    assert [line[1] for line in first] == [200, 280, 360, 440]
    assert [line[1] for line in second] == [520, 600, 680, 760, 840, 920]


def test_a_short_line_of_one_word_is_a_line_not_a_mark():
    page = _written_page([(200, 150, 850), (280, 150, 260), (360, 150, 850)])
    lines = text_lines.find_lines(page, (140, 190, 860, 420))
    assert len(lines) == 3 and lines[1][2] < 330  # the one-word line, on its own


def test_pale_pencil_with_no_dark_ink_is_still_read():
    page = _written_page([(200 + 80 * i, 150, 850) for i in range(5)], ink=185)
    assert len(text_lines.find_lines(page, (140, 190, 860, 600))) == 5


def test_a_scanners_dark_border_is_not_a_line():
    page = _written_page([(200 + 80 * i, 150, 850) for i in range(4)])
    page[150:175, :] = 15  # a solid dark band across the scan
    lines = text_lines.find_lines(page, (140, 140, 860, 520))
    assert len(lines) == 4 and min(line[1] for line in lines) >= 190


def test_a_page_number_over_the_first_line_stays_out_of_it():
    page = _written_page([(200 + 80 * i, 150, 850) for i in range(6)])
    page[150:172, 495:510] = 20  # "2", centred above the text
    lines = text_lines.find_lines(page, (140, 140, 860, 700))
    first = min(lines, key=lambda line: line[1])
    assert first[1] >= 195 and first[2] - first[0] > 600
