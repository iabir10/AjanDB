"""Second review (backend/second_review.py and its /api/second-reviews
routes): a finished book sent to someone else to double-check, publishing
locked until they approve it, their checks and comments page by page, sent
back and sent again, and saves that would overwrite someone else's edit
refused."""
import base64

import pytest
from fastapi.testclient import TestClient

from backend import db, main as main_module, originals, sources

BOOK = "บ้านพอ book.pdf"
PAGES = ["Page one as reviewed", "Page two as reviewed"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test.sqlite3")
    real_get_connection = db.get_connection  # captured before patching, to avoid calling itself
    monkeypatch.setattr(main_module.db, "get_connection", lambda: real_get_connection(db_path))
    return TestClient(main_module.app)


def _store_book(tmp_path, *, with_scans=True, needs_review=(False, False), name=BOOK):
    """A two-page book as a finished review leaves it: its pages in the
    library and its original PDF kept."""
    conn = main_module.db.get_connection()
    try:
        main_module.db.insert_chunks(conn, name, "pdf", "Dhamma", [
            {"page_number": n + 1, "markdown": text, "confidence": 90.0, "needs_review": flag}
            for n, (text, flag) in enumerate(zip(PAGES, needs_review))])
    finally:
        conn.close()
    if with_scans:
        import pymupdf
        pdf = pymupdf.open()
        for text in PAGES:
            pdf.new_page().insert_text((72, 72), text)
        path = str(tmp_path / "original.pdf")
        pdf.save(path)
        originals.save(path, name, len(PAGES))


def _book(client):
    return client.get("/api/books").json()[0]


def _send(client, email="checker@example.com", **extra):
    return client.post("/api/second-reviews", json={
        "source_filename": BOOK, "total_pages": 2, "reviewer_email": email,
        "requested_by": "Reviewer One", "note": "Please look at page 2", **extra})


def _chunk(client, page_number):
    book = client.get(f"/api/books/{_book(client)['id']}").json()
    return next(c for c in book["chunks"] if c["page_number"] == page_number)


def test_a_book_sent_for_a_second_review_cant_be_published_until_its_approved(client, tmp_path):
    _store_book(tmp_path)
    book_id = _book(client)["id"]
    assert client.post(f"/api/books/{book_id}/ready-for-publish", json={"ready": True}).status_code == 200

    sent = _send(client)
    assert sent.status_code == 200, sent.text
    request = sent.json()
    assert request["status"] == "waiting" and request["round"] == 1
    assert (request["reviewer_email"], request["requested_by"], request["note"]) == (
        "checker@example.com", "Reviewer One", "Please look at page 2")
    assert len(request["token"]) >= 16
    assert (request["pages_checked"], request["pages_stored"], request["comments"]) == (0, 2, 0)

    # It isn't final any more: unmarked, and it can't be marked again yet.
    book = _book(client)
    assert book["ready_for_publish"] == 0
    assert book["second_review"]["status"] == "waiting"
    refused = client.post(f"/api/books/{book_id}/ready-for-publish", json={"ready": True})
    assert refused.status_code == 409
    assert refused.json()["detail"] == "Waiting for the second review by checker@example.com."
    assert client.get(f"/api/books/{book_id}/export/docx").status_code == 409
    # Unmarking is always fine.
    assert client.post(f"/api/books/{book_id}/ready-for-publish", json={"ready": False}).status_code == 200

    listed = client.get("/api/second-reviews").json()
    assert [r["token"] for r in listed] == [request["token"]]


def test_a_request_needs_an_email_a_book_and_a_finished_review(client, tmp_path):
    _store_book(tmp_path)
    bad = _send(client, email="not an email")
    assert bad.status_code == 400 and bad.json()["detail"] == "That doesn't look like an email address."
    assert _send(client, email="two@example.com, three@example.com").status_code == 400

    unknown = client.post("/api/second-reviews", json={
        "source_filename": "nothing.pdf", "total_pages": 2, "reviewer_email": "checker@example.com"})
    assert unknown.status_code == 404

    # Still being reviewed page by page (listed under Unfinished reviews).
    pdf = tmp_path / "copy.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    sources.save(str(pdf), BOOK, 2, {"engine": "classical", "next_index": 1})
    unfinished = _send(client)
    assert unfinished.status_code == 409
    assert "Unfinished reviews" in unfinished.json()["detail"]


def test_only_one_second_review_waits_at_a_time(client, tmp_path):
    _store_book(tmp_path)
    assert _send(client).status_code == 200
    again = _send(client, email="someone.else@example.com")
    assert again.status_code == 409
    assert again.json()["detail"].startswith("It's already waiting for checker@example.com")


def test_the_second_reviewer_checks_each_page_beside_its_scan(client, tmp_path):
    _store_book(tmp_path, needs_review=(True, False))
    token = _send(client).json()["token"]

    view = client.get(f"/api/second-reviews/{token}").json()
    assert view["has_scans"] is True and view["missing_pages"] == []
    assert [(p["page_number"], p["needs_review"], p["checked"]) for p in view["pages"]] == [
        (1, True, False), (2, False, False)]

    page = client.get(f"/api/second-reviews/{token}/pages/1").json()
    assert page["markdown"] == "Page one as reviewed" and page["typos"] == []
    assert base64.b64decode(page["image_base64"]).startswith(b"\x89PNG")

    # A fix typed in and the page ticked: saved, and no longer flagged.
    saved = client.put(f"/api/second-reviews/{token}/pages/1", json={
        "markdown": "Page one, corrected", "base_markdown": "Page one as reviewed", "checked": True})
    assert saved.status_code == 200, saved.text
    assert (saved.json()["markdown"], saved.json()["checked"], saved.json()["needs_review"]) == (
        "Page one, corrected", True, False)
    assert _chunk(client, 1)["markdown"] == "Page one, corrected"
    assert _chunk(client, 1)["needs_review"] == 0

    # A comment alone leaves the text and the tick as they were.
    commented = client.put(f"/api/second-reviews/{token}/pages/2", json={"comment": "Is this word right?"})
    assert (commented.json()["comment"], commented.json()["checked"]) == ("Is this word right?", False)
    assert _chunk(client, 2)["markdown"] == "Page two as reviewed"
    view = client.get(f"/api/second-reviews/{token}").json()
    assert (view["pages_checked"], view["comments"]) == (1, 1)


def test_a_book_without_a_kept_pdf_is_checked_on_its_text_alone(client, tmp_path):
    _store_book(tmp_path, with_scans=False)
    token = _send(client).json()["token"]
    assert client.get(f"/api/second-reviews/{token}").json()["has_scans"] is False
    page = client.get(f"/api/second-reviews/{token}/pages/2").json()
    assert page["image_base64"] == "" and page["markdown"] == "Page two as reviewed"
    assert client.get(f"/api/second-reviews/{token}/pages/9").status_code == 404


def test_an_edit_to_a_page_someone_else_changed_meanwhile_is_refused(client, tmp_path):
    _store_book(tmp_path)
    token = _send(client).json()["token"]
    # Reviewer 1 corrects page 1 from the library while the second reviewer has it open...
    doc_id = _chunk(client, 1)["id"]
    assert client.put(f"/api/documents/{doc_id}", json={
        "markdown": "Page one, fixed by reviewer 1", "needs_review": False,
        "base_markdown": "Page one as reviewed"}).status_code == 200

    # ...so the second reviewer's save, made against the old text, would undo it.
    stale = client.put(f"/api/second-reviews/{token}/pages/1", json={
        "markdown": "Page one, fixed by reviewer 2", "base_markdown": "Page one as reviewed"})
    assert stale.status_code == 409
    assert stale.json()["detail"] == ("Someone else changed page 1 since you opened it - "
                                      "reload it to see their version.")
    assert _chunk(client, 1)["markdown"] == "Page one, fixed by reviewer 1"


def test_the_library_page_editor_refuses_a_stale_save_too(client, tmp_path):
    _store_book(tmp_path)
    doc_id = _chunk(client, 2)["id"]
    stale = client.put(f"/api/documents/{doc_id}", json={
        "markdown": "Mine", "needs_review": False, "base_markdown": "Not what it says now"})
    assert stale.status_code == 409 and "Someone else changed page 2" in stale.json()["detail"]
    two_lines = client.put(f"/api/documents/{doc_id}", json={
        "markdown": "Line one\nLine two", "needs_review": False, "base_markdown": "Page two as reviewed"})
    assert two_lines.status_code == 200
    # Line endings changed on the way through a text box don't count as a change.
    fine = client.put(f"/api/documents/{doc_id}", json={
        "markdown": "Mine", "needs_review": False, "base_markdown": "Line one\r\nLine two"})
    assert fine.status_code == 200
    # Saves that don't say what they started from work as before.
    assert client.put(f"/api/documents/{doc_id}", json={"markdown": "Again", "needs_review": False}).status_code == 200


def test_sent_back_flags_the_commented_pages_and_sending_again_starts_a_new_round(client, tmp_path):
    _store_book(tmp_path)
    token = _send(client).json()["token"]
    book_id = _book(client)["id"]
    # Nothing to tell reviewer 1 what to fix: refused.
    empty = client.post(f"/api/second-reviews/{token}/send-back", json={})
    assert empty.status_code == 400

    client.put(f"/api/second-reviews/{token}/pages/1", json={"checked": True})
    client.put(f"/api/second-reviews/{token}/pages/2", json={"checked": True, "comment": "Line 3 is wrong"})
    sent_back = client.post(f"/api/second-reviews/{token}/send-back", json={
        "decided_by": "Checker", "note": "One page to fix"})
    assert sent_back.status_code == 200, sent_back.text
    assert (sent_back.json()["status"], sent_back.json()["decided_by"], sent_back.json()["decision_note"]) == (
        "sent_back", "Checker", "One page to fix")

    # Reviewer 1 sees what to fix: the page flagged, with its comment.
    book = client.get(f"/api/books/{book_id}").json()
    assert book["review_comments"] == {"2": "Line 3 is wrong"}
    assert book["second_review"]["status"] == "sent_back"
    assert [c["needs_review"] for c in book["chunks"]] == [0, 1]
    refused = client.post(f"/api/books/{book_id}/ready-for-publish", json={"ready": True})
    assert refused.status_code == 409 and "sent it back" in refused.json()["detail"]
    # The second reviewer can't change anything meanwhile.
    closed = client.put(f"/api/second-reviews/{token}/pages/1", json={"comment": "x"})
    assert closed.status_code == 409 and "sent back to Reviewer One" in closed.json()["detail"]

    # Fixed, and sent again: the same link, a new round; the commented page
    # to check again, last round's comment kept for reference.
    again = _send(client, note="Fixed line 3")
    assert again.status_code == 200, again.text
    assert (again.json()["token"], again.json()["status"], again.json()["round"]) == (token, "waiting", 2)
    assert again.json()["decided_by"] == ""
    pages = client.get(f"/api/second-reviews/{token}").json()["pages"]
    assert [(p["checked"], p["comment"], p["previous_comment"]) for p in pages] == [
        (True, "", ""), (False, "", "Line 3 is wrong")]
    assert client.get(f"/api/books/{book_id}").json()["review_comments"] == {}


def test_approving_unlocks_publishing(client, tmp_path):
    _store_book(tmp_path)
    token = _send(client).json()["token"]
    book_id = _book(client)["id"]
    for n in (1, 2):
        client.put(f"/api/second-reviews/{token}/pages/{n}", json={"checked": True})
    approved = client.post(f"/api/second-reviews/{token}/approve", json={})
    assert approved.status_code == 200, approved.text
    # Nobody typed a name: it's recorded as the reviewer it was sent to.
    assert (approved.json()["status"], approved.json()["decided_by"]) == ("approved", "checker@example.com")
    assert approved.json()["decided_at"]

    assert client.get("/api/second-reviews").json() == []  # nothing open any more
    assert client.post(f"/api/books/{book_id}/ready-for-publish", json={"ready": True}).status_code == 200
    assert client.get(f"/api/books/{book_id}/export/docx").status_code == 200
    finished = client.put(f"/api/second-reviews/{token}/pages/1", json={"comment": "late"})
    assert finished.status_code == 409
    assert finished.json()["detail"] == "This second review is finished - checker@example.com approved it."
    assert client.post(f"/api/second-reviews/{token}/approve", json={}).status_code == 409


def test_cancelling_unlocks_publishing_and_a_new_request_can_follow(client, tmp_path):
    _store_book(tmp_path)
    token = _send(client).json()["token"]
    book_id = _book(client)["id"]
    cancelled = client.post(f"/api/second-reviews/{token}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert client.post(f"/api/books/{book_id}/ready-for-publish", json={"ready": True}).status_code == 200
    assert client.post(f"/api/second-reviews/{token}/cancel").status_code == 409

    fresh = _send(client, email="another@example.com").json()
    assert fresh["token"] != token and fresh["round"] == 1
    assert _book(client)["second_review"]["reviewer_email"] == "another@example.com"


def test_deleting_the_book_deletes_its_second_reviews(client, tmp_path):
    _store_book(tmp_path)
    token = _send(client).json()["token"]
    client.put(f"/api/second-reviews/{token}/pages/1", json={"checked": True})
    assert client.delete(f"/api/books/{_book(client)['id']}").status_code == 200
    gone = client.get(f"/api/second-reviews/{token}")
    assert gone.status_code == 404
    assert client.get("/api/second-reviews").json() == []

    # The same file stored again starts with no second review.
    _store_book(tmp_path)
    assert _book(client)["second_review"] is None


def test_long_notes_and_comments_are_refused_rather_than_cut(client, tmp_path):
    _store_book(tmp_path)
    assert _send(client, note="x" * 2001).status_code == 400
    token = _send(client).json()["token"]
    long_comment = client.put(f"/api/second-reviews/{token}/pages/1", json={"comment": "x" * 2001})
    assert long_comment.status_code == 400
    assert long_comment.json()["detail"] == "Keep the comment under 2000 characters."


def test_a_tick_holds_only_for_the_text_that_was_checked(client, tmp_path):
    """Reviewer 1 changing a page after it was checked - fixing it while it's
    sent back, say - puts it back on the list to check, so an approval always
    covers the text as it is."""
    _store_book(tmp_path)
    token = _send(client).json()["token"]
    for n in (1, 2):
        client.put(f"/api/second-reviews/{token}/pages/{n}", json={"checked": True})
    client.put(f"/api/second-reviews/{token}/pages/2", json={"comment": "Fix line 1"})
    client.post(f"/api/second-reviews/{token}/send-back", json={})

    # While it's back with them, reviewer 1 also changes page 1 - checked earlier.
    doc_id = _chunk(client, 1)["id"]
    client.put(f"/api/documents/{doc_id}", json={"markdown": "Page one, reworded", "needs_review": False})
    _send(client)
    view = client.get(f"/api/second-reviews/{token}").json()
    assert [(p["checked"], p["changed_since_check"]) for p in view["pages"]] == [(False, True), (False, False)]
    assert view["pages_checked"] == 0
    assert client.get(f"/api/second-reviews/{token}/pages/1").json()["changed_since_check"] is True

    # Checked again as it is now: it holds again.
    again = client.put(f"/api/second-reviews/{token}/pages/1", json={
        "checked": True, "base_markdown": "Page one, reworded"})
    assert (again.json()["checked"], again.json()["changed_since_check"]) == (True, False)


def test_a_tick_on_a_page_someone_else_changed_meanwhile_is_refused(client, tmp_path):
    _store_book(tmp_path)
    token = _send(client).json()["token"]
    doc_id = _chunk(client, 2)["id"]
    client.put(f"/api/documents/{doc_id}", json={"markdown": "Page two, changed", "needs_review": False})
    # Looked at the old text, ticked: it would vouch for text they haven't seen.
    stale = client.put(f"/api/second-reviews/{token}/pages/2", json={
        "checked": True, "base_markdown": "Page two as reviewed"})
    assert stale.status_code == 409 and stale.json()["detail"].startswith("Someone else changed page 2")
    assert client.get(f"/api/second-reviews/{token}/pages/2").json()["checked"] is False


def test_the_second_reviewers_own_fix_keeps_a_checked_page_checked(client, tmp_path):
    _store_book(tmp_path)
    token = _send(client).json()["token"]
    client.put(f"/api/second-reviews/{token}/pages/1", json={"checked": True})
    # Back to it later, a typo fixed, moved on without ticking again.
    fixed = client.put(f"/api/second-reviews/{token}/pages/1", json={
        "markdown": "Page one, typo fixed", "base_markdown": "Page one as reviewed"})
    assert (fixed.json()["markdown"], fixed.json()["checked"]) == ("Page one, typo fixed", True)
    # Unticked on purpose: not checked.
    unticked = client.put(f"/api/second-reviews/{token}/pages/1", json={"checked": False})
    assert unticked.json()["checked"] is False


def test_sent_at_is_when_the_round_was_sent_not_the_last_page_saved(client, tmp_path, monkeypatch):
    from backend import second_review
    _store_book(tmp_path)
    times = iter(["2026-12-06T08:00:00+00:00", "2026-12-06T09:00:00+00:00", "2026-12-06T10:00:00+00:00",
                  "2026-12-06T11:00:00+00:00", "2026-12-06T12:00:00+00:00"])
    monkeypatch.setattr(second_review, "_now", lambda: next(times))
    sent = _send(client).json()
    assert sent["sent_at"] == sent["created_at"] == "2026-12-06T08:00:00+00:00"
    token = sent["token"]
    client.put(f"/api/second-reviews/{token}/pages/1", json={"comment": "Hm"})        # 09:00
    client.post(f"/api/second-reviews/{token}/send-back", json={})                     # 10:00
    again = _send(client).json()                                                        # 11:00
    assert (again["sent_at"], again["created_at"]) == ("2026-12-06T11:00:00+00:00", "2026-12-06T08:00:00+00:00")
    client.put(f"/api/second-reviews/{token}/pages/2", json={"checked": True})          # 12:00
    listed = client.get("/api/second-reviews").json()[0]
    assert (listed["sent_at"], listed["updated_at"]) == ("2026-12-06T11:00:00+00:00", "2026-12-06T12:00:00+00:00")


def test_two_sends_of_the_same_book_at_once_make_one_request(client, tmp_path):
    """Two people pressing Send together: each send takes the write lock
    first, so the second sees the first and is refused."""
    import threading
    _store_book(tmp_path)
    results, start = [], threading.Barrier(4)

    def send(n):
        start.wait()
        results.append(_send(client, email=f"checker{n}@example.com").status_code)

    threads = [threading.Thread(target=send, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [200, 409, 409, 409]
    assert len(client.get("/api/second-reviews").json()) == 1


def test_two_saves_of_the_same_page_at_once_keep_one_and_refuse_the_other(client, tmp_path):
    """Reviewer 1 (from the library) and the second reviewer saving page 2,
    both from the text they opened: one save wins and the others are told to
    reload - none is overwritten without a word."""
    import threading
    _store_book(tmp_path)
    token = _send(client).json()["token"]
    doc_id = _chunk(client, 2)["id"]
    results, start = [], threading.Barrier(4)

    def save(n):
        start.wait()
        if n % 2:
            res = client.put(f"/api/documents/{doc_id}", json={
                "markdown": f"Reviewer 1's fix {n}", "needs_review": False, "base_markdown": PAGES[1]})
        else:
            res = client.put(f"/api/second-reviews/{token}/pages/2", json={
                "markdown": f"Reviewer 2's fix {n}", "base_markdown": PAGES[1]})
        results.append((res.status_code, n))

    threads = [threading.Thread(target=save, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(code for code, _ in results) == [200, 409, 409, 409]
    winner = next(n for code, n in results if code == 200)
    assert _chunk(client, 2)["markdown"].endswith(f"fix {winner}")


def test_a_database_from_before_the_tick_and_sent_columns_is_brought_up_to_date(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.sqlite3")
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE second_reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, source_filename TEXT NOT NULL,
            total_pages INTEGER NOT NULL, token TEXT NOT NULL UNIQUE, reviewer_email TEXT NOT NULL,
            requested_by TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'waiting', round INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, decided_by TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '', decided_at TEXT);
        CREATE TABLE second_review_pages (review_id INTEGER NOT NULL, page_number INTEGER NOT NULL,
            checked INTEGER NOT NULL DEFAULT 0, comment TEXT NOT NULL DEFAULT '',
            previous_comment TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
            PRIMARY KEY (review_id, page_number));
    """)
    old.close()
    conn = db.get_connection(path)
    try:
        columns = {t: {r["name"] for r in conn.execute(f"PRAGMA table_info({t})")}
                   for t in ("second_reviews", "second_review_pages")}
    finally:
        conn.close()
    assert "sent_at" in columns["second_reviews"] and "checked_hash" in columns["second_review_pages"]


def test_a_tick_made_before_ticks_recorded_their_text_still_counts(client, tmp_path):
    _store_book(tmp_path)
    token = _send(client).json()["token"]
    client.put(f"/api/second-reviews/{token}/pages/1", json={"checked": True})
    conn = main_module.db.get_connection()
    try:  # as a tick made by the first version of this feature was stored
        conn.execute("UPDATE second_review_pages SET checked_hash = ''")
        conn.commit()
    finally:
        conn.close()
    page = client.get(f"/api/second-reviews/{token}/pages/1").json()
    assert (page["checked"], page["changed_since_check"]) == (True, False)
