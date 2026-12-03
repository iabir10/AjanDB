import base64

from fastapi.testclient import TestClient

from backend import main as main_module

HTML = {"Accept": "text/html,application/xhtml+xml"}  # what a browser sends when opening a page


def _auth(password: str, user: str = "tester") -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


def test_no_password_configured_leaves_the_app_open():
    client = TestClient(main_module.app)
    assert client.get("/").status_code == 200
    assert client.get("/api/qna/documents").status_code == 200
    assert client.get("/login?next=/", follow_redirects=False).status_code == 303  # nothing to sign in to


def test_a_browser_gets_the_apps_own_sign_in_page_not_a_pop_up(monkeypatch):
    """The browser's built-in HTTP Basic pop-up didn't show in some browsers
    (a tester just saw a blank page), so there's no WWW-Authenticate header
    any more - a page gets a sign-in form, an API call a plain 401."""
    monkeypatch.setenv("AJANDB_PASSWORD", "lotus-2568")
    client = TestClient(main_module.app)

    page = client.get("/", headers=HTML)
    assert page.status_code == 401
    assert "www-authenticate" not in page.headers
    assert '<form method="post" action="/login">' in page.text
    assert 'name="password" type="password"' in page.text
    assert "Content-Security-Policy" in page.headers  # same protections as the app's own pages

    for path in ("/api/qna/documents", "/api/books", "/app.js"):
        blocked = client.get(path)
        assert blocked.status_code == 401, path
        assert "www-authenticate" not in blocked.headers
        assert blocked.json()["detail"].startswith("Not signed in")
    assert client.delete("/api/qna/documents/1").status_code == 401  # destructive calls too


def test_the_right_password_signs_in_with_a_cookie_and_returns_to_the_page(monkeypatch):
    monkeypatch.setenv("AJANDB_PASSWORD", "lotus-2568")
    client = TestClient(main_module.app)

    wrong = client.post("/login", data={"password": "nope", "next": "/"}, follow_redirects=False)
    assert wrong.status_code == 401
    assert "That password isn&#x27;t right" in wrong.text or "That password isn't right" in wrong.text
    assert "set-cookie" not in wrong.headers

    right = client.post("/login", data={"password": "lotus-2568", "next": "/?tab=search"}, follow_redirects=False)
    assert right.status_code == 303
    assert right.headers["location"] == "/?tab=search"
    cookie = right.headers["set-cookie"]
    assert "ajandb_auth=" in cookie and "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    assert "lotus-2568" not in cookie, "the password itself never goes into the cookie"

    # The client keeps the cookie, as a browser would: the app opens now.
    assert client.get("/", headers=HTML).status_code == 200
    assert client.get("/api/qna/documents").status_code == 200

    # A new password signs everyone out.
    monkeypatch.setenv("AJANDB_PASSWORD", "lotus-2569")
    assert client.get("/api/qna/documents").status_code == 401


def test_sign_in_only_ever_returns_to_a_page_on_this_site(monkeypatch):
    monkeypatch.setenv("AJANDB_PASSWORD", "lotus-2568")
    client = TestClient(main_module.app)
    for target in ("https://evil.example/", "//evil.example/", "/\\evil.example", "", None):
        data = {"password": "lotus-2568"} if target is None else {"password": "lotus-2568", "next": target}
        resp = client.post("/login", data=data, follow_redirects=False)
        assert resp.headers["location"] == "/", target
    # The page that asked for the password is where the form leads back to.
    form = TestClient(main_module.app).get("/index.html?x=1", headers=HTML)  # a browser not signed in yet
    assert 'name="next" value="/index.html?x=1"' in form.text


def test_the_cookie_is_secure_behind_https(monkeypatch):
    monkeypatch.setenv("AJANDB_PASSWORD", "lotus-2568")
    client = TestClient(main_module.app)
    behind_caddy = client.post("/login", data={"password": "lotus-2568"}, headers={"X-Forwarded-Proto": "https"},
                               follow_redirects=False)
    assert "Secure" in behind_caddy.headers["set-cookie"]
    local = TestClient(main_module.app).post("/login", data={"password": "lotus-2568"}, follow_redirects=False)
    assert "Secure" not in local.headers["set-cookie"]


def test_scripts_can_still_send_the_password_with_http_basic(monkeypatch):
    monkeypatch.setenv("AJANDB_PASSWORD", "lotus-2568")
    client = TestClient(main_module.app)
    assert client.get("/", headers=_auth("wrong")).status_code == 401
    assert client.get("/", headers={"Authorization": "Basic !!!not-base64"}).status_code == 401
    assert client.get("/", headers=_auth("lotus-2568")).status_code == 200
    # Any username works - testers only need the one shared password.
    assert client.get("/api/qna/documents", headers=_auth("lotus-2568", user="somchai")).status_code == 200


def test_thai_password_works(monkeypatch):
    monkeypatch.setenv("AJANDB_PASSWORD", "ธรรมะ")
    client = TestClient(main_module.app)
    assert client.get("/", headers=_auth("ธรรมะ")).status_code == 200
    assert client.post("/login", data={"password": "ธรรมะ"}, follow_redirects=False).status_code == 303
