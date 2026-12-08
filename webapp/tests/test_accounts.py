"""User accounts (backend/accounts.py and main.py's sign-in check): setting
them up, signing in as yourself, choosing your own password, the viewer and
editor roles, admins managing accounts, who did what recorded and shown -
and API keys kept out of everything the server stores or prints."""
import re
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from backend import accounts, db, main as main_module, review, second_review
from backend.redact import redact_keys

ADMIN = {"name": "Apinya", "email": "jip@example.com", "password": "admin-pass-1"}


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = str(tmp_path / "test.sqlite3")
    real_get_connection = db.get_connection  # captured before patching, to avoid calling itself
    monkeypatch.setattr(db, "get_connection", lambda: real_get_connection(path))
    monkeypatch.delenv("AJANDB_PASSWORD", raising=False)
    review._sessions.clear()
    yield path
    review._sessions.clear()


def _client():
    return TestClient(main_module.app)


def _set_up(client=None, **extra):
    client = client or _client()
    res = client.post("/setup", data={**ADMIN, "password2": ADMIN["password"], **extra}, follow_redirects=False)
    assert res.status_code == 303, res.text
    return client


def _add(admin, name, email, role="editor", is_admin=False):
    res = admin.post("/api/users", json={"name": name, "email": email, "role": role, "is_admin": is_admin})
    assert res.status_code == 200, res.text
    return res.json()


def _signed_in_as(email, temporary, password="my-own-pass"):
    """A fresh browser: signs in with the one-time password and chooses its own."""
    client = _client()
    res = client.post("/login", data={"email": email, "password": temporary, "next": "/"}, follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"].startswith("/password"), res.text
    res = client.post("/password", data={"password": password, "password2": password, "next": "/"},
                      follow_redirects=False)
    assert res.status_code == 303, res.text
    return client


def _store_book(name="Book.pdf", pages=("Page one", "Page two"), added_by=None, reviewed=False):
    conn = db.get_connection()
    try:
        db.insert_chunks(conn, name, "pdf", "Dhamma", [
            {"page_number": n + 1, "markdown": text, "confidence": 90.0, "needs_review": False}
            for n, text in enumerate(pages)], added_by=added_by, reviewed=reviewed)
    finally:
        conn.close()


def _body_attrs(html):
    return dict(re.findall(r'(data-[a-z]+)="([^"]*)"', re.search(r"<body[^>]*>", html).group(0)))


# --- Before accounts, nothing changes ---

def test_without_accounts_the_app_works_as_before(db_path):
    client = _client()
    assert client.get("/api/books").status_code == 200
    assert client.get("/api/me").json() == {"accounts": False, "user": None}
    attrs = _body_attrs(client.get("/").text)
    assert attrs["data-accounts"] == "off" and attrs["data-role"] == "editor"
    assert attrs["data-setup"] == "web"  # no site password: this computer, set up from the website
    # Nobody can make an account but through /setup.
    assert client.post("/api/users", json={"name": "X", "email": "x@example.com"}).status_code == 403
    assert client.get("/api/editors").json() == []


# --- Setting up ---

def test_setup_makes_the_first_admin_and_signs_them_in(db_path):
    client = _client()
    assert "Set up accounts" in client.get("/setup").text
    _set_up(client)
    me = client.get("/api/me").json()
    assert me["accounts"] is True
    assert me["user"]["name"] == "Apinya" and me["user"]["role"] == "editor" and me["user"]["is_admin"] is True
    attrs = _body_attrs(client.get("/").text)
    assert attrs["data-accounts"] == "on" and attrs["data-role"] == "editor"
    assert '"name": "Apinya"' in attrs["data-user"].replace("&quot;", '"')
    # It happens once.
    assert client.get("/setup", follow_redirects=False).headers["location"] == "/login"
    again = _client().post("/setup", data={"name": "Mallory", "email": "m@example.com",
                                           "password": "takeover-1", "password2": "takeover-1"},
                           follow_redirects=False)
    assert again.status_code == 303 and again.headers["location"] == "/login"
    assert len(client.get("/api/users").json()) == 1


def test_on_a_server_the_website_never_makes_the_first_admin(db_path, monkeypatch):
    """Everyone who tests the site knows its password - so on a server the
    first admin is made from the terminal (make_admin.py), not by whoever
    reaches /setup first."""
    monkeypatch.setenv("AJANDB_PASSWORD", "site-secret")
    tester = _client()
    tester.post("/login", data={"password": "site-secret"})
    assert tester.get("/api/books").status_code == 200
    assert _body_attrs(tester.get("/").text)["data-setup"] == "server"
    page = tester.get("/setup")
    assert page.status_code == 200 and "from the server&#x27;s terminal" in page.text
    assert "python -m backend.make_admin" in page.text and 'name="password"' not in page.text
    claim = tester.post("/setup", data={**ADMIN, "password2": ADMIN["password"], "site_password": "site-secret"},
                        follow_redirects=False)
    assert claim.status_code == 403
    assert tester.get("/api/me").json() == {"accounts": False, "user": None}  # nobody was made admin


def test_the_terminal_command_makes_an_admin_and_gets_one_back_in(db_path, monkeypatch, capsys):
    from backend import make_admin
    monkeypatch.setenv("AJANDB_PASSWORD", "site-secret")
    assert make_admin.main(["Ali Abir", "Ali@Example.com"]) == 0
    printed = capsys.readouterr().out
    assert "Made an admin account for Ali Abir <ali@example.com>." in printed
    temporary = re.search(r"One-time password: (\S+)", printed).group(1)
    # Accounts have started: the shared password lets nobody in any more.
    tester = _client()
    tester.post("/login", data={"password": "site-secret"})
    assert tester.get("/api/books").status_code == 401
    ali = _signed_in_as("ali@example.com", temporary, password="ali-pass-123")
    me = ali.get("/api/me").json()["user"]
    assert me["is_admin"] is True and me["role"] == "editor"

    # Locked out later (made a viewer, turned off, password forgotten): the command gets them back.
    conn = db.get_connection()
    try:
        conn.execute("UPDATE users SET role = 'viewer', is_admin = 0, disabled = 1")
        conn.commit()
    finally:
        conn.close()
    assert make_admin.main(["Anyone", "ali@example.com"]) == 0
    printed = capsys.readouterr().out
    assert "Reset an admin account for Ali Abir <ali@example.com>." in printed
    again = re.search(r"One-time password: (\S+)", printed).group(1)
    assert _client().post("/login", data={"email": "ali@example.com", "password": "ali-pass-123"}).status_code == 401
    back = _signed_in_as("ali@example.com", again, password="ali-pass-456")
    me = back.get("/api/me").json()["user"]
    assert me["is_admin"] is True and me["role"] == "editor" and me["disabled"] is False
    assert make_admin.main(["X", "not-an-email"]) == 1


def test_setup_checks_what_it_is_given(db_path):
    client = _client()
    mismatch = client.post("/setup", data={**ADMIN, "password2": "something-else"})
    assert mismatch.status_code == 400 and "don&#x27;t match" in mismatch.text
    short = client.post("/setup", data={**ADMIN, "password": "short", "password2": "short"})
    assert short.status_code == 400 and "at least 8 characters" in short.text
    bad_email = client.post("/setup", data={**ADMIN, "email": "not-an-email", "password2": ADMIN["password"]})
    assert bad_email.status_code == 400 and "look like an email" in bad_email.text
    assert client.get("/api/me").json()["accounts"] is False


# --- Signing in ---

def test_once_accounts_start_everything_needs_signing_in(db_path):
    _set_up()
    stranger = _client()
    page = stranger.get("/", headers={"accept": "text/html"})
    assert page.status_code == 401 and 'name="email"' in page.text and "WWW-Authenticate" not in page.headers
    assert stranger.get("/api/books").status_code == 401
    assert stranger.get("/style.css").status_code == 401


def test_a_wrong_email_and_a_wrong_password_get_the_same_answer(db_path):
    _set_up()
    no_such = _client().post("/login", data={"email": "nobody@example.com", "password": "admin-pass-1"})
    wrong = _client().post("/login", data={"email": ADMIN["email"], "password": "wrong-pass"})
    for res in (no_such, wrong):
        assert res.status_code == 401 and "That email and password don&#x27;t match an account." in res.text
    # The email typed stays in the form; the password doesn't.
    assert 'value="jip@example.com"' in wrong.text


def test_signing_in_returns_to_the_page_asked_for_and_signing_out_ends_it(db_path):
    _set_up()
    client = _client()
    res = client.post("/login", data={"email": "JIP@example.com ", "password": ADMIN["password"],
                                       "next": "/?second-review=abc"}, follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/?second-review=abc"
    cookie = res.headers["set-cookie"]
    assert "ajandb_session=" in cookie and "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    assert client.get("/api/me").json()["user"]["email"] == "jip@example.com"
    assert client.post("/logout").status_code == 200
    assert client.get("/api/books").status_code == 401
    # Only ever back to a page on this site.
    other = _client().post("/login", data={"email": ADMIN["email"], "password": ADMIN["password"],
                                           "next": "//evil.example"}, follow_redirects=False)
    assert other.headers["location"] == "/"


def test_with_accounts_a_script_signs_in_through_the_form_not_http_basic(db_path):
    """HTTP Basic would let a script try passwords as fast as it liked; the
    sign-in form slows a wrong guess down."""
    _set_up()
    assert _client().get("/api/books", auth=(ADMIN["email"], ADMIN["password"])).status_code == 401
    script = _client()
    script.post("/login", data={"email": ADMIN["email"], "password": ADMIN["password"]})
    assert script.get("/api/books").status_code == 200


# --- Accounts an admin makes ---

def test_an_admin_adds_someone_who_chooses_their_own_password_at_first_sign_in(db_path):
    admin = _set_up()
    added = _add(admin, "Malee", "Malee@Example.com", role="editor")
    assert added["user"]["email"] == "malee@example.com" and added["user"]["must_change_password"] is True
    temporary = added["temporary_password"]
    assert re.fullmatch(r"[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}", temporary)

    client = _client()
    res = client.post("/login", data={"email": "malee@example.com", "password": temporary, "next": "/#search"},
                      follow_redirects=False)
    assert res.headers["location"] == "/password?next=%2F%23search"
    # Nothing else until they've chosen their own.
    assert client.get("/api/books").status_code == 403
    assert client.get("/", headers={"accept": "text/html"}, follow_redirects=False).headers["location"].startswith("/password")
    assert "Welcome, Malee" in client.get("/password").text
    mismatch = client.post("/password", data={"password": "malee-pass-1", "password2": "malee-pass-2"})
    assert mismatch.status_code == 400
    done = client.post("/password", data={"password": "malee-pass-1", "password2": "malee-pass-1",
                                           "next": "/#search"}, follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"] == "/#search"
    assert client.get("/api/books").status_code == 200
    # The one-time password worked once.
    assert _client().post("/login", data={"email": "malee@example.com", "password": temporary}).status_code == 401
    assert _client().post("/login", data={"email": "malee@example.com", "password": "malee-pass-1"},
                          follow_redirects=False).status_code == 303


def test_an_email_has_one_account(db_path):
    admin = _set_up()
    _add(admin, "Malee", "malee@example.com")
    twice = admin.post("/api/users", json={"name": "Malee 2", "email": "MALEE@example.com", "role": "viewer"})
    assert twice.status_code == 409 and twice.json()["detail"] == "There's already an account for malee@example.com."
    viewer_admin = admin.post("/api/users", json={"name": "V", "email": "v@example.com", "role": "viewer",
                                                  "is_admin": True})
    assert viewer_admin.status_code == 400 and viewer_admin.json()["detail"] == "An admin needs the editor role too."


def test_only_admins_manage_accounts(db_path):
    admin = _set_up()
    editor = _signed_in_as("malee@example.com", _add(admin, "Malee", "malee@example.com")["temporary_password"])
    for res in (editor.get("/api/users"), editor.post("/api/users", json={"name": "X", "email": "x@example.com"}),
                editor.patch("/api/users/1", json={"role": "viewer"}), editor.post("/api/users/1/reset-password")):
        assert res.status_code == 403 and res.json()["detail"] == "Only an admin can manage accounts."


def test_there_is_always_an_admin_left(db_path):
    admin = _set_up()
    me = admin.get("/api/me").json()["user"]["id"]
    alone = admin.patch(f"/api/users/{me}", json={"is_admin": False})
    assert alone.status_code == 409 and alone.json()["detail"].startswith("Keep at least one admin")
    myself = admin.patch(f"/api/users/{me}", json={"disabled": True})
    assert myself.status_code == 400 and myself.json()["detail"] == "You can't turn off your own account."
    other = _add(admin, "Ali", "ali@example.com", is_admin=True)["user"]["id"]
    assert admin.patch(f"/api/users/{me}", json={"is_admin": False}).json()["is_admin"] is False
    # Now no longer an admin, Jip can't manage accounts.
    assert admin.get("/api/users").status_code == 403
    assert other


def test_turning_an_account_off_signs_it_out_and_keeps_it_out(db_path):
    admin = _set_up()
    added = _add(admin, "Malee", "malee@example.com")
    malee = _signed_in_as("malee@example.com", added["temporary_password"])
    assert malee.get("/api/books").status_code == 200
    assert admin.patch(f"/api/users/{added['user']['id']}", json={"disabled": True}).json()["disabled"] is True
    assert malee.get("/api/books").status_code == 401
    assert _client().post("/login", data={"email": "malee@example.com", "password": "my-own-pass"}).status_code == 401
    assert [u["disabled"] for u in admin.get("/api/users").json()] == [False, True]  # turned-off accounts last


def test_a_reset_gives_a_new_one_time_password_and_signs_them_out_everywhere(db_path):
    admin = _set_up()
    added = _add(admin, "Malee", "malee@example.com")
    malee = _signed_in_as("malee@example.com", added["temporary_password"])
    res = admin.post(f"/api/users/{added['user']['id']}/reset-password")
    temporary = res.json()["temporary_password"]
    assert malee.get("/api/books").status_code == 401
    assert _client().post("/login", data={"email": "malee@example.com", "password": "my-own-pass"}).status_code == 401
    _signed_in_as("malee@example.com", temporary, password="newer-pass-1")


def test_changing_your_own_password_needs_the_current_one(db_path):
    admin = _set_up()
    other_browser = _client()
    other_browser.post("/login", data={"email": ADMIN["email"], "password": ADMIN["password"]})
    wrong = admin.post("/api/me/password", json={"current_password": "nope", "new_password": "another-pass-1"})
    assert wrong.status_code == 400 and wrong.json()["detail"] == "Your current password isn't right."
    assert admin.post("/api/me/password", json={"current_password": ADMIN["password"],
                                                 "new_password": "another-pass-1"}).json() == {"changed": True}
    assert admin.get("/api/books").status_code == 200            # this browser stays signed in
    assert other_browser.get("/api/books").status_code == 401    # every other one is signed out


# --- Roles ---

def test_a_viewer_reads_and_exports_but_cannot_change_the_library(db_path):
    _store_book()
    admin = _set_up()
    viewer = _signed_in_as("som@example.com", _add(admin, "Somchai", "som@example.com", role="viewer")["temporary_password"])
    assert _body_attrs(viewer.get("/").text)["data-role"] == "viewer"
    book = viewer.get("/api/books").json()[0]
    assert viewer.get(f"/api/books/{book['id']}").status_code == 200
    assert viewer.get(f"/api/books/{book['id']}/export").status_code == 200
    assert viewer.get("/api/search?q=Page").status_code == 200
    doc_id = viewer.get(f"/api/books/{book['id']}").json()["chunks"][0]["id"]
    refused = [
        viewer.put(f"/api/documents/{doc_id}", json={"markdown": "Changed", "needs_review": False}),
        viewer.delete(f"/api/books/{book['id']}"),
        viewer.post(f"/api/books/{book['id']}/ready-for-publish", json={"ready": True}),
        viewer.put(f"/api/books/{book['id']}/labels", json={"key": "content", "value": "QnA"}),
        viewer.post("/api/second-reviews", json={"source_filename": "Book.pdf", "total_pages": 2,
                                                 "reviewer_email": "jip@example.com"}),
        viewer.post("/api/upload", files={"file": ("a.txt", b"hello")}),
        viewer.post("/api/reviews/discard", json={"source_filename": "Book.pdf", "total_pages": 2}),
    ]
    for res in refused:
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == "You can read the library but not change it - ask an admin for editor access."
    assert viewer.get(f"/api/books/{book['id']}").json()["chunks"][0]["markdown"] == "Page one"
    # Their own requests that change nothing are fine.
    assert viewer.post("/api/generate", json={"instruction": "x", "output_mode": "copy_paste"}).status_code != 403
    assert viewer.post("/api/me/password", json={"current_password": "my-own-pass",
                                                  "new_password": "viewer-pass-2"}).status_code == 200


# --- Who did what ---

def test_a_page_by_page_review_records_its_reviewer_and_the_library_shows_it(db_path, tmp_path):
    import make_test_pdf
    admin = _set_up()
    malee_id = _add(admin, "Malee", "malee@example.com")["user"]["id"]
    conn = db.get_connection()
    try:
        malee = accounts.get_user(conn, malee_id)
    finally:
        conn.close()
    pdf = str(tmp_path / "upload.pdf")
    shutil.copy(make_test_pdf.build(str(tmp_path / "_fixture.pdf")), pdf)
    token = accounts.use(malee)  # as the sign-in check does for her requests
    try:
        started = review.start(pdf, "book.pdf", langs="eng+tha")
        assert admin.get("/api/books").json() == []
        review.approve(started["session_id"])
    finally:
        accounts.done(token)

    book = admin.get("/api/books").json()[0]
    assert book["reviewed_by"] == ["Malee"] and book["last_reviewed_at"]
    assert book["reviewing_now"] == "Malee"  # page 2 is open on her screen
    unfinished = admin.get("/api/reviews/unfinished").json()[0]
    assert unfinished["open_by"] == "Malee" and unfinished["user_name"] == "Malee"
    page = admin.get(f"/api/books/{book['id']}").json()["chunks"][0]
    assert page["reviewed_by_name"] == "Malee" and page["added_by_name"] == "Malee" and page["edited_by_name"] is None

    # Jip corrects it later from the library.
    res = admin.put(f"/api/documents/{page['id']}", json={"markdown": "Corrected", "needs_review": False,
                                                          "base_markdown": page["markdown"]})
    assert res.status_code == 200
    page = admin.get(f"/api/books/{book['id']}").json()["chunks"][0]
    assert page["edited_by_name"] == "Apinya" and page["edited_at"] and page["reviewed_by_name"] == "Malee"
    # A save that changes only the flag isn't a correction.
    admin.put(f"/api/documents/{page['id']}", json={"markdown": "Corrected", "needs_review": True})
    assert admin.get(f"/api/books/{book['id']}").json()["chunks"][0]["edited_at"] == page["edited_at"]

    review._sessions.clear()  # her browser closed: the review waits, paused by her
    book = admin.get("/api/books").json()[0]
    assert book["reviewing_now"] is None and book["review_paused_by"] == "Malee"


def test_an_upload_records_who_added_it_and_ready_for_publish_who_marked_it(db_path):
    admin = _set_up()
    res = admin.post("/api/upload", files={"file": ("Notes.txt", "Patience first.".encode())},
                     data={"engine": "classical"})
    job = res.json()["job_id"]
    for _ in range(200):
        polled = admin.get(f"/api/upload/{job}").json()
        if polled["status"] != "processing":
            break
        time.sleep(0.05)
    assert polled["status"] == "done", polled
    book = admin.get("/api/books").json()[0]
    page = admin.get(f"/api/books/{book['id']}").json()["chunks"][0]
    assert page["added_by_name"] == "Apinya" and page["reviewed_by_name"] is None
    assert admin.post(f"/api/books/{book['id']}/ready-for-publish", json={"ready": True}).status_code == 200
    book = admin.get("/api/books").json()[0]
    assert book["ready_by_name"] == "Apinya" and book["ready_at"]
    admin.post(f"/api/books/{book['id']}/ready-for-publish", json={"ready": False})
    book = admin.get("/api/books").json()[0]
    assert book["ready_by_name"] is None and book["ready_at"] is None


def test_work_from_before_accounts_shows_no_name(db_path):
    _store_book(reviewed=True)
    admin = _set_up()
    book = admin.get("/api/books").json()[0]
    assert book["reviewed_by"] == [] and book["reviewing_now"] is None
    page = admin.get(f"/api/books/{book['id']}").json()["chunks"][0]
    assert page["reviewed_by_name"] is None and page["reviewed_at"]


# --- Second review with accounts ---

def test_a_second_review_goes_to_an_editor_and_only_they_or_an_admin_check_it(db_path):
    _store_book()
    admin = _set_up()
    malee = _signed_in_as("malee@example.com", _add(admin, "Malee", "malee@example.com")["temporary_password"])
    som_added = _add(admin, "Somchai", "som@example.com")
    som = _signed_in_as("som@example.com", som_added["temporary_password"])
    viewer_id = _add(admin, "Vee", "vee@example.com", role="viewer")["user"]["id"]

    editors = malee.get("/api/editors").json()
    assert [e["name"] for e in editors] == ["Apinya", "Malee", "Somchai"]
    send = {"source_filename": "Book.pdf", "total_pages": 2, "note": "Page 2 please"}
    to_self = malee.post("/api/second-reviews", json={**send, "reviewer_user_id": editors[1]["id"]})
    assert to_self.status_code == 400 and to_self.json()["detail"].startswith("Pick someone else")
    to_viewer = malee.post("/api/second-reviews", json={**send, "reviewer_user_id": viewer_id})
    assert to_viewer.status_code == 400 and to_viewer.json()["detail"] == "Pick one of the editors to send it to."

    sent = malee.post("/api/second-reviews", json={**send, "reviewer_user_id": som_added["user"]["id"],
                                                   "requested_by": "typed, and ignored"}).json()
    assert sent["reviewer_email"] == "som@example.com" and sent["reviewer_name"] == "Somchai"
    assert sent["requested_by"] == "Malee"
    token = sent["token"]
    assert malee.get(f"/api/second-reviews/{token}").json()["can_check"] is False
    assert som.get(f"/api/second-reviews/{token}").json()["can_check"] is True

    refused = malee.put(f"/api/second-reviews/{token}/pages/1", json={"checked": True})
    assert refused.status_code == 403
    assert refused.json()["detail"] == "This second review is for som@example.com - only they or an admin can check it."
    assert som.put(f"/api/second-reviews/{token}/pages/1", json={"checked": True}).json()["checked"] is True
    conn = db.get_connection()
    try:
        state = conn.execute("SELECT checked_by FROM second_review_pages").fetchone()
    finally:
        conn.close()
    assert state["checked_by"] == som_added["user"]["id"]

    # Somchai's verdict is in his name, whatever is typed; only Malee or an admin cancels.
    assert som.post(f"/api/second-reviews/{token}/cancel").status_code == 403
    decided = som.post(f"/api/second-reviews/{token}/approve", json={"decided_by": "someone else"}).json()
    assert decided["decided_by"] == "Somchai" and decided["status"] == "approved"


def test_the_sender_or_an_admin_cancels(db_path):
    _store_book()
    admin = _set_up()
    malee = _signed_in_as("malee@example.com", _add(admin, "Malee", "malee@example.com")["temporary_password"])
    som_id = _add(admin, "Somchai", "som@example.com")["user"]["id"]
    sent = malee.post("/api/second-reviews", json={"source_filename": "Book.pdf", "total_pages": 2,
                                                   "reviewer_user_id": som_id}).json()
    assert sent["can_cancel"] is True
    assert admin.post(f"/api/second-reviews/{sent['token']}/cancel").json()["status"] == "cancelled"


# --- API keys stay out of the server ---

def test_api_keys_are_masked_in_logs_and_job_errors(db_path, capsys):
    text = ("Error code: 401 - Incorrect API key provided: sk-proj-abc123DEF456ghi789. "
            "Also sk-ant-api03-SECRETSECRETSECRET and xai-ABCDEFGHIJKLMNOP, and task-1234567 stays.")
    masked = redact_keys(text)
    for secret in ("abc123DEF456ghi789", "SECRETSECRETSECRET", "ABCDEFGHIJKLMNOP"):
        assert secret not in masked
    assert "sk-pro…[key hidden]" in masked and "task-1234567 stays" in masked
    main_module._upload_log("job12345", "failed: " + text)
    main_module._set_job("job12345", status="error", code=401, detail=text)
    printed = capsys.readouterr().out
    assert "SECRETSECRETSECRET" not in printed
    assert "SECRETSECRETSECRET" not in " ".join(main_module._job_logs["job12345"])
    assert "SECRETSECRETSECRET" not in main_module._jobs["job12345"]["detail"]


def test_a_review_saves_no_api_key_anywhere(db_path, tmp_path):
    import glob
    import make_test_pdf
    from backend import sources
    pdf = str(tmp_path / "upload.pdf")
    shutil.copy(make_test_pdf.build(str(tmp_path / "_fixture.pdf")), pdf)
    key = "sk-ant-api03-NEVERSTOREDNEVERSTORED"
    started = review.start(pdf, "book.pdf", langs="eng+tha", api_key=key)
    review.approve(started["session_id"])
    review.cancel(started["session_id"])
    stored = [open(p, encoding="utf-8").read() for p in glob.glob(f"{sources.SOURCES_DIR}/*.json")]
    assert stored and not any("NEVERSTORED" in s for s in stored)
    with open(db_path, "rb") as f:
        assert b"NEVERSTORED" not in f.read()


# --- From the code review ---

def test_the_choose_password_page_only_swaps_a_one_time_password(db_path):
    """Changing a password you chose goes through Change password, which asks
    for the current one - not this page, which doesn't."""
    admin = _set_up()
    taken = admin.post("/password", data={"password": "hijacked-1", "password2": "hijacked-1", "next": "/"},
                       follow_redirects=False)
    assert taken.status_code == 303 and taken.headers["location"] == "/"
    assert _client().post("/login", data={"email": ADMIN["email"], "password": "hijacked-1"}).status_code == 401
    assert _client().post("/login", data={"email": ADMIN["email"], "password": ADMIN["password"]},
                          follow_redirects=False).status_code == 303
    assert admin.get("/api/books").status_code == 200  # and nobody was signed out


def test_not_you_on_the_choose_password_page_signs_out_to_the_sign_in_page(db_path):
    admin = _set_up()
    temporary = _add(admin, "Somchai", "som@example.com")["temporary_password"]
    shared_pc = _client()
    shared_pc.post("/login", data={"email": "som@example.com", "password": temporary})
    page = shared_pc.get("/password").text
    assert "Not Somchai?" in page and 'formaction="/logout"' in page
    out = shared_pc.post("/logout", data={"password": "", "password2": "", "next": "/"}, follow_redirects=False)
    assert out.status_code == 303 and out.headers["location"] == "/login"
    assert 'name="email"' in shared_pc.get("/", headers={"accept": "text/html"}).text  # someone else can sign in
    # The app's own Sign out still gets an answer it can read.
    assert admin.post("/logout").json() == {"signed_out": True}


def test_a_damaged_unfinished_review_file_does_not_break_the_library(db_path, tmp_path):
    import glob
    from backend import sources
    admin = _set_up()
    malee_id = _add(admin, "Malee", "malee@example.com")["user"]["id"]
    conn = db.get_connection()
    try:
        malee = accounts.get_user(conn, malee_id)
    finally:
        conn.close()
    import make_test_pdf
    pdf = str(tmp_path / "upload.pdf")
    shutil.copy(make_test_pdf.build(str(tmp_path / "_fixture.pdf")), pdf)
    token = accounts.use(malee)
    try:
        started = review.start(pdf, "book.pdf", langs="eng+tha")
        review.approve(started["session_id"])
    finally:
        accounts.done(token)
    review._sessions.clear()
    for path in glob.glob(f"{sources.SOURCES_DIR}/*.json"):
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"engine": "classi')  # cut off mid-write
    res = admin.get("/api/books")
    assert res.status_code == 200
    assert res.json()[0]["review_paused_by"] is None and res.json()[0]["reviewed_by"] == ["Malee"]
