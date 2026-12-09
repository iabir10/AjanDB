"""Paragraphs rebuilt from OCR'd lines (pipeline/paragraphs.py) - the
classical engine used to keep every scanned line as a paragraph of its own."""
from pipeline import paragraphs


def _line(left, top, right, height=20):
    return (left, top, right, top + height)


def test_an_indented_first_line_starts_a_paragraph():
    # Two paragraphs, first lines indented (the usual Thai book layout), no
    # extra gap between them - like the page in the user's screenshot. The
    # first paragraph's last line runs to the margin (justified), so only
    # the indent can mark the break.
    lines = [
        _line(160, 100, 1000), _line(100, 130, 1000), _line(100, 160, 1000), _line(100, 190, 1000),
        _line(160, 220, 1000), _line(100, 250, 1000), _line(100, 280, 650),
    ]
    assert paragraphs.paragraph_starts(lines) == [True, False, False, False, True, False, False]


def test_a_larger_gap_starts_a_paragraph_even_without_an_indent():
    lines = [_line(100, 100, 1000), _line(100, 130, 1000), _line(100, 200, 1000), _line(100, 230, 1000)]
    assert paragraphs.paragraph_starts(lines) == [True, False, True, False]


def test_a_short_last_line_ends_its_paragraph():
    lines = [_line(100, 100, 1000), _line(100, 130, 560), _line(100, 160, 1000), _line(100, 190, 1000)]
    assert paragraphs.paragraph_starts(lines) == [True, False, True, False]


def test_moving_up_the_page_is_a_new_column_and_a_new_paragraph():
    lines = [_line(100, 100, 500), _line(100, 130, 500), _line(600, 100, 1000), _line(600, 130, 1000)]
    assert paragraphs.paragraph_starts(lines)[2] is True


def test_edge_cases():
    assert paragraphs.paragraph_starts([]) == []
    assert paragraphs.paragraph_starts([_line(0, 0, 10)]) == [True]


def test_join_lines_reflows_thai_without_spaces_and_drops_word_split_hyphens():
    text, pieces = paragraphs.join_lines(["เป็นหนึ่งในสามเรื่องของธรรม-", "เทศนาที่พระอาจารย์", "เมตตาอบรม"])
    assert text == "เป็นหนึ่งในสามเรื่องของธรรมเทศนาที่พระอาจารย์เมตตาอบรม"
    assert pieces == ["เป็นหนึ่งในสามเรื่องของธรรม", "เทศนาที่พระอาจารย์", "เมตตาอบรม"]
    assert all(p in text for p in pieces)  # per-line confidence spans rely on this


def test_join_lines_for_latin_text():
    text, pieces = paragraphs.join_lines(["This page was scanned from paper. It is well-", "known text,",
                                          "so OCR - and only OCR - reads it.", "Exam-", "ple"])
    # A Latin hyphen at a line's end stays: "well-known" is a word as much as
    # "exam-ple" is a split one, and dropping a real hyphen is the worse
    # mistake. A dash with spaces around it is just text.
    assert text == "This page was scanned from paper. It is well-known text, so OCR - and only OCR - reads it. Exam-ple"
    assert all(p in text for p in pieces)


def test_a_line_ending_with_a_space_ended_between_two_phrases():
    """The vision models leave a space at a line's end where the break fell
    between two phrases - Thai's phrase space, which the end of a printed
    line hides - and the joined text keeps it."""
    text, pieces = paragraphs.join_lines(["การฝึกสมาธิทำให้จิตใจสงบ ", "ความอดทนเป็นตบะ", "อย่างยิ่ง"])
    assert text == "การฝึกสมาธิทำให้จิตใจสงบ ความอดทนเป็นตบะอย่างยิ่ง"
    assert all(p in text for p in pieces)
    assert paragraphs.reflow("การฝึกสมาธิทำให้จิตใจสงบ \nความอดทนเป็นตบะอย่างยิ่ง") == \
        "การฝึกสมาธิทำให้จิตใจสงบ ความอดทนเป็นตบะอย่างยิ่ง"
    # A hyphen between Thai letters only ever split a word.
    assert paragraphs.join_lines(["ธรรม-", "เทศนา"])[0] == "ธรรมเทศนา"


def test_join_lines_mixed_thai_and_digits_or_latin_keeps_a_space():
    text, _ = paragraphs.join_lines(["ปีการศึกษา", "2547 ครับ"])
    assert text == "ปีการศึกษา 2547 ครับ"
    text, _ = paragraphs.join_lines(["ต้องใช้", "OCR ในการอ่าน"])
    assert text == "ต้องใช้ OCR ในการอ่าน"


def test_join_lines_skips_empty_lines():
    text, pieces = paragraphs.join_lines(["first", "  ", "second"])
    assert text == "first second"
    assert pieces == ["first", "", "second"]


# --- Keeping the page's lines for review, joining them back for the book ---

def test_keep_lines_keeps_each_printed_line_as_it_is():
    text, pieces = paragraphs.keep_lines(["“ตาชั่งชีวิต” เป็นหนึ่งในสามเรื่องของธรรม-", " เทศนา ปีการศึกษา ๒๕๔๑ ", ""])
    assert text == "“ตาชั่งชีวิต” เป็นหนึ่งในสามเรื่องของธรรม-\nเทศนา ปีการศึกษา ๒๕๔๑"
    assert pieces == ["“ตาชั่งชีวิต” เป็นหนึ่งในสามเรื่องของธรรม-", "เทศนา ปีการศึกษา ๒๕๔๑", ""]
    assert all(piece in text for piece in pieces)


def test_line_width_leaves_out_thai_vowel_and_tone_marks():
    assert paragraphs.line_width("ไม่") == 2
    assert paragraphs.line_width("สมาธิ") == 4
    assert paragraphs.line_width("abc") == 3


def test_reflow_joins_wrapped_prose_back_into_a_paragraph():
    prose = "การฝึกสมาธิทำให้จิตใจสงบ ความอดทน\nเป็นตบะอย่างยิ่ง ผู้ใดมีความอดทน\nผู้นั้นย่อมมีความสุข"
    assert paragraphs.reflow(prose) == ("การฝึกสมาธิทำให้จิตใจสงบ ความอดทนเป็นตบะอย่างยิ่ง "
                                        "ผู้ใดมีความอดทนผู้นั้นย่อมมีความสุข")
    assert paragraphs.reflow("A long line of English prose that runs\nto the margin and then wraps on.") == \
        "A long line of English prose that runs to the margin and then wraps on."
    assert paragraphs.reflow("เป็นหนึ่งในสามเรื่องของธรรม-\nเทศนาที่พระอาจารย์เมตตาอบรม") == \
        "เป็นหนึ่งในสามเรื่องของธรรมเทศนาที่พระอาจารย์เมตตาอบรม"


def test_reflow_keeps_short_lines_verse_and_lists():
    verse = "นะโม ตัสสะ\nภะคะวะโต\nอะระหะโต"
    full = paragraphs.full_line_width(["การฝึกสมาธิทำให้จิตใจสงบ ความอดทน", "เป็นตบะอย่างยิ่ง ผู้ใดมีความอดทน"])
    assert paragraphs.reflow(verse, full) == verse  # short against the book's full lines
    assert paragraphs.reflow("one line") == "one line"


def test_reflow_items_judges_every_paragraph_against_the_whole_document():
    items = [
        {"kind": "text", "text": "การฝึกสมาธิทำให้จิตใจสงบ ความอดทน\nเป็นตบะอย่างยิ่ง ผู้ใดมีความอดทน\nผู้นั้นย่อมมีความสุข"},
        {"kind": "text", "text": "นะโม ตัสสะ\nภะคะวะโต\nอะระหะโต"},
        {"kind": "image", "image_bytes": b""},
    ]
    paragraphs.reflow_items(items)
    assert "\n" not in items[0]["text"]
    assert items[1]["text"] == "นะโม ตัสสะ\nภะคะวะโต\nอะระหะโต"
