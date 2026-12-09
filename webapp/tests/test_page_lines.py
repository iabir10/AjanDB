"""Pages keep the scan's printed lines (and its punctuation), so the text
beside the scan in the review matches it line for line; the book's outputs -
Word, Markdown, Data Generation - join the lines back into paragraphs
(backend/page_text.py), keeping verse, lists and headings as lines, and only
for pages read since pages kept their lines (lines_kept); and search treats
a phrase that wraps onto the next line as one."""
import io
import os

import docx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend import book_compiler, convert, db, main as main_module, page_text, review

PROSE = "การฝึกสมาธิทำให้จิตใจสงบ ความอดทน\nเป็นตบะอย่างยิ่ง ผู้ใดมีความอดทน\nผู้นั้นย่อมมีความสุข"
PROSE_JOINED = "การฝึกสมาธิทำให้จิตใจสงบ ความอดทนเป็นตบะอย่างยิ่ง ผู้ใดมีความอดทนผู้นั้นย่อมมีความสุข"
CHANT = "นะโม ตัสสะ\nภะคะวะโต\nอะระหะโต"
PAGE = f"## บทนำ\n\n{PROSE}\n\n{CHANT}\n\n- หนึ่ง\n- สอง"


def test_the_book_joins_wrapped_prose_and_keeps_verse_lists_and_headings():
    assert page_text.as_book(PAGE) == f"## บทนำ\n\n{PROSE_JOINED}\n\n{CHANT}\n\n- หนึ่ง\n- สอง"


def test_english_lines_join_with_a_space_and_a_line_end_hyphen_stays():
    text = "The morning bell rings at four and the monks walk\nslowly to the hall, where the well-\nknown bell is."
    assert page_text.as_book(text) == ("The morning bell rings at four and the monks walk slowly to the hall, "
                                       "where the well-known bell is.")


def test_a_phrase_space_hidden_by_a_line_end_comes_back_in_the_book_and_in_search(tmp_path):
    """A line ending with a space (the model's sign that the break fell
    between two phrases) is joined with that space, in the book and in what
    search sees."""
    page = "การฝึกสมาธิทำให้จิตใจสงบ \nความอดทนเป็นตบะอย่างยิ่ง ผู้ใดมีความ\nอดทนผู้นั้นย่อมมีความสุข"
    assert page_text.as_book(page) == ("การฝึกสมาธิทำให้จิตใจสงบ ความอดทนเป็นตบะอย่างยิ่ง "
                                       "ผู้ใดมีความอดทนผู้นั้นย่อมมีความสุข")
    conn = db.get_connection(str(tmp_path / "p.sqlite3"))
    db.insert_chunks(conn, "a.pdf", "pdf", "", [{"page_number": 1, "markdown": page, "confidence": 90,
                                                 "needs_review": False, "lines_kept": True}])
    assert "สงบ <mark>ความอดทน</mark>" in db.search(conn, "ความอดทน")[0]["snippet"]
    assert [r["page_number"] for r in db.search(conn, "มีความอดทนผู้นั้น")] == [1]  # wraps mid-phrase
    conn.close()


def test_the_app_brings_the_database_up_to_date_before_its_first_request(tmp_path, monkeypatch):
    path = str(tmp_path / "start.sqlite3")
    real = db.get_connection
    monkeypatch.setattr(main_module.db, "get_connection", lambda: real(path))
    with TestClient(main_module.app):  # the server starting
        import sqlite3
        conn = sqlite3.connect(path)
        try:
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
    assert "documents_search" in names and version == db._SEARCH_INDEX_VERSION


def test_pages_from_before_and_text_files_are_left_as_they_were():
    """Only pages read since pages kept their lines are joined (lines_kept):
    an older page's paragraphs are already one line each and its chant's
    lines are meant as lines; a text file's line breaks are its author's."""
    old = f"{PROSE_JOINED}\n\n{CHANT}"
    pages = [{"page_number": 1, "markdown": old, "lines_kept": 0},
             {"page_number": 2, "markdown": "a line\nof a text file", "lines_kept": 0}]
    assert page_text.book_pages(pages) == pages
    assert page_text.book_text(pages[0]) == old


def test_a_chant_page_stays_lines_when_the_book_around_it_is_prose():
    """Judged against the whole book's full line, not the page's own."""
    pages = [{"page_number": 1, "markdown": PROSE, "lines_kept": 1},
             {"page_number": 2, "markdown": "นะโม ตัสสะ\nภะคะวะโต\nอะระหะ", "lines_kept": 1}]
    book = page_text.book_pages(pages)
    assert book[0]["markdown"] == PROSE_JOINED
    assert book[1]["markdown"] == "นะโม ตัสสะ\nภะคะวะโต\nอะระหะ"


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = str(tmp_path / "test.sqlite3")
    real = db.get_connection
    monkeypatch.setattr(main_module.db, "get_connection", lambda: real(path))
    conn = db.get_connection()
    db.insert_chunks(conn, "หนังสือ.pdf", "pdf", "ธรรมะ", [
        {"page_number": 1, "markdown": PAGE, "confidence": 99.0, "needs_review": False, "lines_kept": True}])
    conn.close()
    return TestClient(main_module.app)


def test_the_word_and_markdown_exports_are_paragraphs(client):
    book = client.get("/api/books").json()[0]
    markdown = client.get(f"/api/books/{book['id']}/export").text
    assert PROSE_JOINED in markdown and CHANT in markdown
    draft = client.get(f"/api/books/{book['id']}/export/docx-draft")
    paragraphs = [p.text for p in docx.Document(io.BytesIO(draft.content)).paragraphs]
    assert PROSE_JOINED in paragraphs
    assert CHANT in paragraphs  # the chant: one paragraph, its lines kept
    # The library itself still has the page as printed.
    assert PROSE in client.get(f"/api/books/{book['id']}").json()["chunks"][0]["markdown"]


def test_data_generation_works_from_paragraphs(client):
    conn = db.get_connection()
    try:
        found = book_compiler.retrieve_matches("ความอดทน", conn)
    finally:
        conn.close()
    assert PROSE_JOINED in found[0]["markdown"]


def test_search_finds_a_phrase_that_wraps_onto_the_next_line(tmp_path):
    conn = db.get_connection(str(tmp_path / "s.sqlite3"))
    db.insert_chunks(conn, "a.pdf", "pdf", "", [{"page_number": 1, "confidence": 90, "needs_review": False,
                                                 "markdown": "การฝึกสมาธิทำให้จิตใจสงบ ความ\nอดทนเป็นตบะ\n\na well-\nknown text"}])
    for query, marked in (("ความอดทน", "<mark>ความอดทน</mark>"), ("อดทน", "<mark>อดทน</mark>"),
                          ("well-known", "<mark>well-known</mark>")):
        results = db.search(conn, query)
        assert [r["page_number"] for r in results] == [1], query
        assert marked in results[0]["snippet"], (query, results[0]["snippet"])
    conn.close()


def _scanned_paragraph_pdf(path):
    """A scan of one three-line English paragraph, its first two lines full
    (Tesseract here reads English)."""
    font = os.path.join(os.environ.get("TEST_PDF_FONT_DIR", ""), "NotoSans-Regular.ttf")
    lines = ["The morning bell rings at four o'clock and the",
             "monks walk slowly through the dark cool hall to",
             "sit together."]
    src = pymupdf.open()
    page = src.new_page(width=595, height=842)
    page.insert_font(fontname="noto", fontfile=font)
    for n, line in enumerate(lines):
        page.insert_text((72, 120 + 26 * n), line, fontname="noto", fontsize=15)
    pix = page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
    out = pymupdf.open()
    out.new_page(width=595, height=842).insert_image(pymupdf.Rect(0, 0, 595, 842), stream=pix.tobytes("png"))
    out.save(path)


def test_classical_ocr_keeps_a_scanned_paragraphs_printed_lines(tmp_path):
    path = str(tmp_path / "scan.pdf")
    _scanned_paragraph_pdf(path)
    chunk = convert.pdf_to_markdown(path)[0]
    assert chunk["lines_kept"] is True
    markdown = chunk["markdown"]
    body = [line for line in markdown.split("\n") if line.strip() and not line.startswith("#")]
    assert len(body) == 3, markdown
    assert body[0].startswith("The morning bell") and body[1].startswith("monks walk") and body[2].startswith("sit")
    assert "\n\n" not in markdown.split("The morning bell", 1)[1].split("sit together", 1)[0]  # one paragraph
    assert page_text.as_book(markdown).count("\n") < markdown.count("\n")  # and the book joins it


def test_a_reviewed_page_is_saved_as_keeping_its_lines(tmp_path, monkeypatch):
    path = str(tmp_path / "test.sqlite3")
    real = db.get_connection
    monkeypatch.setattr(review.db, "get_connection", lambda: real(path))
    pdf = str(tmp_path / "scan.pdf")
    _scanned_paragraph_pdf(pdf)
    try:
        started = review.start(pdf, "scan.pdf", langs="eng")
        assert started["page"]["lines_kept"] is True
        review.approve(started["session_id"])
    finally:
        review._sessions.clear()
    conn = real(path)
    try:
        assert conn.execute("SELECT lines_kept FROM documents").fetchone()[0] == 1
    finally:
        conn.close()
