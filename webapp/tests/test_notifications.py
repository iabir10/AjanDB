"""In-app notifications (backend/notifications.py): who hears what - a book
sent to them for a second review, theirs approved, sent back or cancelled,
their review taken over, their role changed - and the bell's list and
read marks. Plus "being reviewed now" only for a review someone is at."""
import shutil
import time

from backend import accounts, db, notifications, review
from tests.test_accounts import _add, _client, _set_up, _signed_in_as, _store_book, db_path  # noqa: F401 - fixture


def _bell(client):
    res = client.get("/api/notifications")
    assert res.status_code == 200, res.text
    return res.json()


def _team():
    _store_book()
    jip = _set_up()
    malee = _signed_in_as("malee@example.com", _add(jip, "Malee", "malee@example.com")["temporary_password"])
    som_added = _add(jip, "Somchai", "som@example.com")
    som = _signed_in_as("som@example.com", som_added["temporary_password"])
    return jip, malee, som, som_added["user"]["id"]


def test_a_second_review_tells_the_reviewer_and_its_verdict_tells_the_sender(db_path):
    jip, malee, som, som_id = _team()
    assert _bell(som) == {"unread": 0, "items": []}
    sent = malee.post("/api/second-reviews", json={"source_filename": "Book.pdf", "total_pages": 2,
                                                   "reviewer_user_id": som_id, "note": "Page 2 please"}).json()
    bell = _bell(som)
    assert bell["unread"] == 1
    item = bell["items"][0]
    assert item["message"] == "Malee sent you Book.pdf for a second review: “Page 2 please”"
    assert item["kind"] == "second_review_request" and item["token"] == sent["token"]
    assert item["actor_name"] == "Malee" and item["source_filename"] == "Book.pdf" and item["read"] is False
    assert _bell(malee)["unread"] == 0  # nothing about your own doing

    token = sent["token"]
    som.put(f"/api/second-reviews/{token}/pages/2", json={"comment": "A word is missing"})
    som.post(f"/api/second-reviews/{token}/send-back", json={"note": ""})
    assert _bell(malee)["items"][0]["message"] == "Somchai sent Book.pdf back to you with 1 comment to fix"

    malee.post("/api/second-reviews", json={"source_filename": "Book.pdf", "total_pages": 2,
                                            "reviewer_user_id": som_id, "note": "Fixed it"})
    assert _bell(som)["items"][0]["message"] == "Malee sent Book.pdf back to you after fixing it: “Fixed it”"
    som.post(f"/api/second-reviews/{token}/approve", json={})
    bell = _bell(malee)
    assert bell["unread"] == 2
    assert bell["items"][0]["message"] == "Somchai approved the second review of Book.pdf - it can be published"
    assert [i["kind"] for i in bell["items"]] == ["second_review_approved", "second_review_sent_back"]


def test_cancelling_tells_the_reviewer_and_an_admin_cancelling_tells_the_sender(db_path):
    jip, malee, som, som_id = _team()
    send = {"source_filename": "Book.pdf", "total_pages": 2, "reviewer_user_id": som_id}
    first = malee.post("/api/second-reviews", json=send).json()
    malee.post(f"/api/second-reviews/{first['token']}/cancel")
    assert _bell(som)["items"][0]["message"] == ("Malee cancelled the second review of Book.pdf - "
                                                 "there's nothing to check now")
    assert _bell(malee)["unread"] == 0

    second = malee.post("/api/second-reviews", json=send).json()
    jip.post(f"/api/second-reviews/{second['token']}/cancel")
    assert _bell(malee)["items"][0]["message"] == "Apinya cancelled your second review of Book.pdf"
    assert _bell(som)["items"][0]["message"].startswith("Apinya cancelled the second review of Book.pdf")


def test_the_bell_marks_one_or_all_read_and_only_your_own(db_path):
    jip, malee, som, som_id = _team()
    send = {"source_filename": "Book.pdf", "total_pages": 2, "reviewer_user_id": som_id}
    for _ in range(2):
        sent = malee.post("/api/second-reviews", json=send).json()
        malee.post(f"/api/second-reviews/{sent['token']}/cancel")
    bell = _bell(som)
    assert bell["unread"] == 4
    first = bell["items"][0]["id"]
    assert malee.post("/api/notifications/read", json={"ids": [first]}).json() == {"marked": 0}  # not hers
    assert som.post("/api/notifications/read", json={"ids": [first]}).json() == {"marked": 1}
    bell = _bell(som)
    assert bell["unread"] == 3 and bell["items"][0]["read"] is True
    assert som.post("/api/notifications/read", json={}).json() == {"marked": 3}
    assert _bell(som)["unread"] == 0


def test_a_role_change_tells_the_person_and_a_viewer_can_clear_their_bell(db_path):
    jip = _set_up()
    added = _add(jip, "Vee", "vee@example.com", role="editor")
    vee = _signed_in_as("vee@example.com", added["temporary_password"])
    jip.patch(f"/api/users/{added['user']['id']}", json={"role": "viewer"})
    bell = _bell(vee)
    assert bell["items"][0]["message"] == "Apinya made you a viewer - reload AjanDB to see what's changed."
    assert vee.post("/api/notifications/read", json={}).status_code == 200  # a viewer may
    jip.patch(f"/api/users/{added['user']['id']}", json={"name": "Vee V"})  # not a role change
    assert _bell(vee)["unread"] == 0


def test_no_notifications_before_accounts_or_about_your_own_doing(db_path):
    client = _client()
    assert client.get("/api/notifications").json() == {"unread": 0, "items": []}
    assert client.post("/api/notifications/read", json={}).json() == {"marked": 0}
    conn = db.get_connection()
    try:
        assert notifications.notify(conn, None, "x", "nobody to tell") is False
        assert notifications.notify(conn, 3, "x", "your own doing", actor_id=3) is False
    finally:
        conn.close()
    assert notifications.quote("") == ""
    assert notifications.quote("a  b") == ": “a b”"
    assert notifications.quote("x" * 200) == ": “" + "x" * 140 + "…”"


def _start_review_as(user, tmp_path):
    import make_test_pdf
    pdf = str(tmp_path / "upload.pdf")
    shutil.copy(make_test_pdf.build(str(tmp_path / "_fixture.pdf")), pdf)
    token = accounts.use(user)
    try:
        started = review.start(pdf, "book.pdf", langs="eng+tha")
        review.approve(started["session_id"])
    finally:
        accounts.done(token)
    return started["session_id"]


def _user(email):
    conn = db.get_connection()
    try:
        return accounts.find_by_email(conn, email)
    finally:
        conn.close()


def test_a_review_taken_over_tells_whoever_had_it_open(db_path, tmp_path):
    jip = _set_up()
    _add(jip, "Malee", "malee@example.com")
    _start_review_as(_user("malee@example.com"), tmp_path)
    res = jip.post("/api/reviews/resume", json={"source_filename": "book.pdf", "total_pages": 3})
    assert res.status_code == 200, res.text
    conn = db.get_connection()
    try:
        bell = notifications.for_user(conn, _user("malee@example.com")["id"])
    finally:
        conn.close()
    assert bell["items"][0]["message"] == ("Apinya took over the review of book.pdf - it was open on your "
                                           "screen. The pages you approved are saved.")
    assert bell["items"][0]["kind"] == "review_taken_over"


def test_a_review_left_idle_is_no_longer_being_reviewed_now(db_path, tmp_path):
    jip = _set_up()
    _add(jip, "Malee", "malee@example.com")
    session_id = _start_review_as(_user("malee@example.com"), tmp_path)
    book = jip.get("/api/books").json()[0]
    assert book["reviewing_now"] == "Malee" and book["review_paused_by"] is None

    review._sessions[session_id]["active_at"] = time.time() - review.ACTIVE_WINDOW_SECONDS - 5
    book = jip.get("/api/books").json()[0]
    assert book["reviewing_now"] is None and book["review_paused_by"] == "Malee"
    # Still open somewhere, though - Resume would take it over from her.
    unfinished = jip.get("/api/reviews/unfinished").json()[0]
    assert unfinished["open_now"] is True and unfinished["open_by"] == "Malee"
