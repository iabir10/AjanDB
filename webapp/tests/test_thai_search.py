"""Thai search (backend/thai_search.py and db.search): Thai has no spaces
between words, so the index keeps every page's Thai split into words, and a
search also looks for Thai as plain text - a word inside a sentence, part of
a compound, a short word, and words that differ only by a tone mark."""
import sqlite3

import pytest

from backend import book_compiler, db, thai_search

PAGES = [
    "การฝึกสมาธิทำให้จิตใจสงบ ความอดทนเป็นตบะอย่างยิ่ง",
    "ไม่ใช่ไม้ Patience is the highest practice. Café",
]


@pytest.fixture
def conn(tmp_path):
    conn = db.get_connection(str(tmp_path / "test.sqlite3"))
    db.insert_chunks(conn, "คำสอน.pdf", "pdf", "ธรรมะ", [
        {"page_number": n + 1, "markdown": text, "confidence": 90.0, "needs_review": False}
        for n, text in enumerate(PAGES)])
    yield conn
    conn.close()


def _pages(conn, query):
    return [r["page_number"] for r in db.search(conn, query)]


def test_a_thai_word_inside_a_sentence_is_found_and_highlighted(conn):
    """It wasn't: the whole unspaced run was one word to the index."""
    for word in ("สมาธิ", "จิตใจ", "ความอดทน", "ตบะ"):
        results = db.search(conn, word)
        assert [r["page_number"] for r in results] == [1], word
        assert f"<mark>{word}</mark>" in results[0]["snippet"]
    assert "<mark>สมาธิ</mark>ทำให้" in db.search(conn, "สมาธิ")[0]["snippet"]


def test_tone_marks_tell_words_apart(conn):
    assert "<mark>ไม่</mark>ใช่" in db.search(conn, "ไม่")[0]["snippet"]
    assert "ใช่<mark>ไม้</mark>" in db.search(conn, "ไม้")[0]["snippet"]
    assert _pages(conn, "ไม") == [2]  # the plain letters, inside both


def test_part_of_a_compound_or_a_short_word_is_found_as_plain_text(conn):
    """ความอดทน is one word to the splitter; อดทน is found inside it."""
    results = db.search(conn, "อดทน")
    assert [r["page_number"] for r in results] == [1]
    assert "ความ<mark>อดทน</mark>เป็น" in results[0]["snippet"]
    assert _pages(conn, "ใจ") == [1]


def test_word_matches_come_before_plain_text_ones(tmp_path):
    conn = db.get_connection(str(tmp_path / "order.sqlite3"))
    db.insert_chunks(conn, "a.pdf", "pdf", "", [
        {"page_number": 1, "markdown": "ความอดทนเป็นตบะ", "confidence": 90, "needs_review": False},
        {"page_number": 2, "markdown": "อดทนไว้", "confidence": 90, "needs_review": False}])
    assert _pages(conn, "อดทน") == [2, 1]  # the word itself first, then inside ความอดทน
    conn.close()


def test_the_beginning_of_a_thai_word_finds_it(conn):
    assert "<mark>สมาธิ</mark>" in db.search(conn, "สมา")[0]["snippet"]


def test_english_and_names_still_work(conn):
    assert _pages(conn, "patience") == [2]
    assert _pages(conn, "cafe") == [2]  # accents still folded for Latin text
    assert sorted(_pages(conn, "คำสอน")) == [1, 2]  # the book's name
    assert sorted(_pages(conn, "ธรรมะ")) == [1, 2]  # its category
    assert _pages(conn, '"<b>') == []


def test_no_hidden_separators_reach_the_page(conn):
    for query in ("สมาธิ", "patience"):
        for result in db.search(conn, query):
            assert thai_search.SEPARATOR not in result["snippet"]


def test_a_corrected_page_is_found_by_its_new_words(conn):
    doc_id = db.search(conn, "สมาธิ")[0]["id"]
    db.update_document(conn, doc_id, "การเจริญปัญญาทำให้เห็นธรรม", False)
    assert _pages(conn, "สมาธิ") == []
    assert _pages(conn, "ปัญญา") == [1]
    db.update_document(conn, doc_id, "การเจริญปัญญาทำให้เห็นธรรม", True)  # only the flag: nothing to redo
    assert _pages(conn, "ปัญญา") == [1]


def test_a_page_replaced_by_a_new_upload_is_not_found_either_way(conn):
    db.insert_chunks(conn, "คำสอน.pdf", "pdf", "ธรรมะ", [
        {"page_number": 1, "markdown": "หน้าใหม่ทั้งหมด", "confidence": 90, "needs_review": False}], total_pages=2)
    assert _pages(conn, "สมาธิ") == []   # the old word, through the index
    assert _pages(conn, "อดทน") == []    # and as plain text
    assert _pages(conn, "หน้าใหม่") == [1]


def test_a_deleted_book_leaves_the_index(conn):
    book_id = db.list_books(conn)[0]["id"]
    db.delete_book(conn, book_id)
    assert conn.execute("SELECT COUNT(*) FROM documents_search").fetchone()[0] == 0
    assert _pages(conn, "สมาธิ") == []


def test_a_database_from_before_is_reindexed_once(tmp_path):
    path = str(tmp_path / "old.sqlite3")
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT, source_filename TEXT NOT NULL, source_type TEXT NOT NULL,
            page_number INTEGER NOT NULL DEFAULT 1, total_pages INTEGER NOT NULL DEFAULT 1,
            uploaded_at TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'Uncategorized',
            markdown TEXT NOT NULL, confidence REAL, needs_review INTEGER NOT NULL DEFAULT 0);
        CREATE VIRTUAL TABLE documents_fts USING fts5(
            source_filename, markdown, category, content='documents', content_rowid='id');
        CREATE TRIGGER documents_ai AFTER INSERT ON documents BEGIN
            INSERT INTO documents_fts(rowid, source_filename, markdown, category)
            VALUES (new.id, new.source_filename, new.markdown, new.category);
        END;
        INSERT INTO documents (source_filename, source_type, uploaded_at, markdown)
        VALUES ('old.pdf', 'pdf', '2026-11-01T00:00:00', 'การฝึกสมาธิทำให้จิตใจสงบ');
    """)
    old.commit()
    old.close()

    conn = db.get_connection(path)
    assert _pages(conn, "สมาธิ") == [1]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert "documents_fts" not in tables and "documents_ai" not in tables
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db._SEARCH_INDEX_VERSION
    conn.close()
    again = db.get_connection(path)  # once only: nothing doubled
    assert again.execute("SELECT COUNT(*) FROM documents_search").fetchone()[0] == 1
    again.close()


def test_data_generation_finds_pages_for_a_thai_instruction(conn):
    """Its topic search splits a Thai instruction into words and drops the
    instruction words, as it does in English."""
    assert book_compiler._extract_keywords("รวบรวมคำสอนเรื่องความอดทนและสมาธิ") == "คำสอน ความอดทน สมาธิ"
    found = book_compiler.retrieve_matches("ช่วยรวบรวมเรื่องความอดทน", conn)
    assert [d["page_number"] for d in found] == [1]
