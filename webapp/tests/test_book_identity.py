"""Regression tests for book identity: a book is keyed by (source_filename,
total_pages), so two *different* files sharing a name and page count used
to merge into one book - shared labels and approval, mixed pages, and the
first upload's bytes served as "the original" of the second. A name is now
claimed per file content (db.claim_book_name / book_identity.claim)."""
import hashlib
import os
import time

from fastapi.testclient import TestClient

from backend import db, main as main_module, originals


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _conn(tmp_path):
    return db.get_connection(str(tmp_path / "identity.sqlite3"))


def _chunk(text):
    return [{"page_number": 1, "markdown": text, "confidence": None, "needs_review": False}]


# --- db.claim_book_name ---

def test_different_content_under_one_name_gets_numbered_names(tmp_path):
    conn = _conn(tmp_path)
    assert db.claim_book_name(conn, "notes.pdf", 10, _sha(b"A")) == "notes.pdf"
    assert db.claim_book_name(conn, "notes.pdf", 10, _sha(b"B")) == "notes (2).pdf"
    assert db.claim_book_name(conn, "notes.pdf", 10, _sha(b"C")) == "notes (3).pdf"
    # Same name, different page count was never a collision.
    assert db.claim_book_name(conn, "notes.pdf", 11, _sha(b"B")) == "notes.pdf"


def test_the_same_content_gets_its_existing_name_back(tmp_path):
    conn = _conn(tmp_path)
    db.claim_book_name(conn, "notes.pdf", 10, _sha(b"A"))
    db.claim_book_name(conn, "notes.pdf", 10, _sha(b"B"))
    assert db.claim_book_name(conn, "notes.pdf", 10, _sha(b"B")) == "notes (2).pdf"
    assert db.claim_book_name(conn, "notes.pdf", 10, _sha(b"A")) == "notes.pdf"


def test_deleting_a_book_frees_its_name(tmp_path):
    conn = _conn(tmp_path)
    db.claim_book_name(conn, "notes.txt", 1, _sha(b"A"))
    db.insert_chunks(conn, "notes.txt", "txt", "Misc", _chunk("A"))
    book_id = db.list_books(conn)[0]["id"]
    db.delete_book(conn, book_id)
    assert db.claim_book_name(conn, "notes.txt", 1, _sha(b"B")) == "notes.txt"


def test_a_pre_existing_book_without_a_recorded_hash_is_never_merged_blindly(tmp_path):
    conn = _conn(tmp_path)
    db.insert_chunks(conn, "old.txt", "txt", "Misc", _chunk("stored before hashes existed"))
    # Nothing known about its content -> treated as a different file.
    assert db.claim_book_name(conn, "old.txt", 1, _sha(b"new")) == "old (2).txt"


def test_a_pre_existing_book_is_recognised_by_its_stored_file(tmp_path):
    conn = _conn(tmp_path)
    db.insert_chunks(conn, "old.txt", "txt", "Misc", _chunk("x"))
    db.insert_chunks(conn, "other.txt", "txt", "Misc", _chunk("y"))
    stored = {"old.txt": _sha(b"same bytes"), "other.txt": _sha(b"something else")}
    lookup = stored.get
    assert db.claim_book_name(conn, "old.txt", 1, _sha(b"same bytes"), legacy_sha256=lookup) == "old.txt"
    assert db.claim_book_name(conn, "other.txt", 1, _sha(b"new"), legacy_sha256=lookup) == "other (2).txt"


def test_a_stale_claim_with_nothing_behind_it_is_reused(tmp_path):
    conn = _conn(tmp_path)
    db.claim_book_name(conn, "notes.pdf", 3, _sha(b"failed upload"))  # nothing ever saved
    assert db.claim_book_name(conn, "notes.pdf", 3, _sha(b"B"), legacy_sha256=lambda n: None) == "notes.pdf"


# --- end to end through /api/upload ---

def _client(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test.sqlite3")
    real_get_connection = db.get_connection
    monkeypatch.setattr(main_module.db, "get_connection", lambda *a: real_get_connection(db_path))
    return TestClient(main_module.app)


def _upload(client, name, data: bytes):
    job_id = client.post("/api/upload", files={"file": (name, data, "text/plain")}).json()["job_id"]
    deadline = time.time() + 10
    while time.time() < deadline:
        poll = client.get(f"/api/upload/{job_id}")
        if poll.json().get("status") != "processing":
            assert poll.status_code == 200, poll.text
            return poll.json()
        time.sleep(0.05)
    raise TimeoutError(job_id)


def test_two_different_same_name_uploads_stay_two_books_with_their_own_originals(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    first = _upload(client, "notes.txt", b"first file - about patience")
    second = _upload(client, "notes.txt", b"second file - about generosity")
    assert first["source_filename"] == "notes.txt"
    assert second["source_filename"] == "notes (2).txt"
    assert any("saving this one as notes (2).txt" in line for line in second.get("log", []))

    books = {b["source_filename"]: b for b in client.get("/api/books").json()}
    assert set(books) == {"notes.txt", "notes (2).txt"}
    for name, expected in (("notes.txt", b"first file - about patience"),
                           ("notes (2).txt", b"second file - about generosity")):
        book_id = books[name]["id"]
        pages = client.get(f"/api/books/{book_id}").json()["chunks"]
        assert [p["markdown"] for p in pages] == [expected.decode()]
        assert client.get(f"/api/books/{book_id}/original/export").content == expected

    # Labels no longer leak between the two.
    client.put(f"/api/books/{books['notes.txt']['id']}/labels", json={"key": "author", "value": "A"})
    labels = {b["source_filename"]: b["labels"] for b in client.get("/api/books").json()}
    assert labels == {"notes.txt": {"author": "A"}, "notes (2).txt": {}}


def test_re_uploading_the_same_file_still_replaces_its_book(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload(client, "notes.txt", b"identical bytes")
    again = _upload(client, "notes.txt", b"identical bytes")
    assert again["source_filename"] == "notes.txt"
    assert [b["source_filename"] for b in client.get("/api/books").json()] == ["notes.txt"]


def test_a_database_failure_after_conversion_ends_the_upload_job(tmp_path, monkeypatch):
    """Regression: the insert ran outside the job's error handling, so a
    failure there left the job 'processing' and the browser polling forever."""
    client = _client(tmp_path, monkeypatch)

    def broken_insert(*a, **kw):
        raise RuntimeError("disk I/O error")

    monkeypatch.setattr(main_module.db, "insert_chunks", broken_insert)
    job_id = client.post("/api/upload", files={"file": ("a.txt", b"text", "text/plain")}).json()["job_id"]
    deadline = time.time() + 10
    while time.time() < deadline:
        poll = client.get(f"/api/upload/{job_id}")
        if poll.status_code != 200 or poll.json().get("status") != "processing":
            break
        time.sleep(0.05)
    assert poll.status_code == 500
    assert "disk I/O error" in poll.json()["detail"]
