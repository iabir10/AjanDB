"""
User accounts: who is signed in, what they may do, and so who did what.

Each person has an account - name, email, their own password - with one of
two roles:
  editor  everything: add books, review, correct pages, second reviews,
          publish, delete, QnA
  viewer  reading: search and read the library, download its exports, and
          use Data Generation with their own API key - nothing that changes
          the library (see refusal())
An admin is an editor with the admin tick: they also add people, set their
role and reset forgotten passwords. There's no sign-up and no email - the
app sends none: an admin creates the account, AjanDB shows a one-time
password to pass on (chat, phone), and the person chooses their own at
first sign-in.

Accounts start with the first one, made on the /setup page (main.py). On a
server with a site password (AJANDB_PASSWORD) that page asks for it, so a
stranger who finds the site can't claim it. Until then the app works as it
did before accounts: open, or behind the shared site password.

API keys have nothing to do with accounts on the server: they stay in each
person's browser (kept per account there) and come with each request. They
are never written to the database, a file or a log here (see redact.py).

Passwords are kept as scrypt hashes. A signed-in browser holds a random
session token; the database keeps only its SHA-256.
"""
import contextvars
import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from . import db

ROLES = ("editor", "viewer")
MIN_PASSWORD = 8
MAX_PASSWORD = 200
MAX_NAME = 200
SESSION_DAYS = 30
_EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1
# One-time passwords are read out or typed from a chat: no 0/O, 1/l/I.
_TEMP_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"

# Writes a viewer may make: their own requests that change nothing in the
# library. Everything else that isn't a GET is an editor's.
VIEWER_WRITES = {
    ("POST", "/api/generate"),    # Data Generation, with their own key
    ("POST", "/api/tts"),         # Read aloud
    ("POST", "/api/me/password"),
    ("POST", "/api/notifications/read"),
}


class AccountError(Exception):
    """A request this refuses; `status` is the HTTP status main.py answers with."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --- Who is making the request on hand (set by main.py's sign-in check) ---

_current: contextvars.ContextVar = contextvars.ContextVar("ajandb_user", default=None)


def use(user: dict | None):
    """Makes `user` the one current_user() gives for this request; returns
    the token done() takes back."""
    return _current.set(user)


def done(token) -> None:
    _current.reset(token)


def current_user() -> dict | None:
    """The signed-in user making this request, or None (no accounts yet)."""
    return _current.get()


def current_user_id() -> int | None:
    user = _current.get()
    return user["id"] if user else None


# --- Passwords ---

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P,
                            dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        candidate = hashlib.scrypt(str(password).encode("utf-8"), salt=bytes.fromhex(salt), n=int(n),
                                   r=int(r), p=int(p), dklen=len(digest) // 2)
    except (ValueError, TypeError):
        return False
    return secrets.compare_digest(candidate.hex(), digest)


# Checked against when there's no such account, so a wrong email takes as
# long as a wrong password - the time doesn't say which emails have accounts.
_NOBODY = hash_password(secrets.token_hex(16))


def temporary_password() -> str:
    """A one-time password to pass on: three groups of four, easy to read out."""
    return "-".join("".join(secrets.choice(_TEMP_ALPHABET) for _ in range(4)) for _ in range(3))


def _check_new_password(password) -> str:
    password = str(password or "")
    if len(password) < MIN_PASSWORD:
        raise AccountError(f"Use at least {MIN_PASSWORD} characters for the password.")
    if len(password) > MAX_PASSWORD:
        raise AccountError(f"Keep the password under {MAX_PASSWORD} characters.")
    return password


def _clean_email(email) -> str:
    email = str(email or "").strip().lower()
    if not _EMAIL_RE.match(email) or len(email) > MAX_NAME:
        raise AccountError("That doesn't look like an email address.")
    return email


def _clean_name(name) -> str:
    name = " ".join(str(name or "").split())
    if not name:
        raise AccountError("Type a name - it's what others see next to this person's work.")
    if len(name) > MAX_NAME:
        raise AccountError(f"Keep the name under {MAX_NAME} characters.")
    return name


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(when: datetime) -> str:
    return when.isoformat(timespec="seconds")


# --- Accounts ---

def enabled(conn) -> bool:
    """Whether accounts have started (the first one has been made)."""
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def get_user(conn, user_id) -> dict | None:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def find_by_email(conn, email) -> dict | None:
    row = conn.execute("SELECT * FROM users WHERE email = ?", (str(email or "").strip().lower(),)).fetchone()
    return dict(row) if row else None


def public(user: dict) -> dict:
    """What the app may show about an account - never its password hash."""
    return {
        "id": user["id"], "name": user["name"], "email": user["email"], "role": user["role"],
        "is_admin": bool(user["is_admin"]), "disabled": bool(user["disabled"]),
        "must_change_password": bool(user["must_change_password"]),
        "created_at": user["created_at"], "last_sign_in_at": user["last_sign_in_at"],
    }


def list_users(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM users ORDER BY disabled, name COLLATE NOCASE").fetchall()
    return [public(dict(r)) for r in rows]


def names(conn) -> dict[int, str]:
    """Every account's name, by id - for showing who did what."""
    return {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM users")}


def editors(conn) -> list[dict]:
    """The accounts a book can be sent to for a second review."""
    rows = conn.execute("SELECT id, name, email FROM users WHERE role = 'editor' AND disabled = 0 "
                        "ORDER BY name COLLATE NOCASE").fetchall()
    return [dict(r) for r in rows]


def _insert(conn, name, email, role, is_admin, password, must_change, created_by) -> int:
    return conn.execute(
        """INSERT INTO users (email, name, role, is_admin, password_hash, must_change_password,
                              disabled, created_at, created_by)
           VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)""",
        (email, name, role, int(bool(is_admin)), hash_password(password), int(bool(must_change)),
         _iso(_now()), created_by)).lastrowid


def create_first_admin(conn, name, email, password) -> dict:
    """The first account - an admin editor, with the password they chose.
    Refused once any account exists (two people setting up at once: one wins)."""
    name, email, password = _clean_name(name), _clean_email(email), _check_new_password(password)
    with db.write_lock(conn):
        if enabled(conn):
            raise AccountError("Accounts are already set up - sign in instead.", 409)
        user_id = _insert(conn, name, email, "editor", True, password, False, None)
    return get_user(conn, user_id)


def create_user(conn, name, email, role, is_admin=False, created_by=None) -> tuple[dict, str]:
    """An admin adds someone: returns their account and the one-time
    password to pass on (they choose their own at first sign-in)."""
    name, email = _clean_name(name), _clean_email(email)
    if role not in ROLES:
        raise AccountError("The role is editor or viewer.")
    if is_admin and role != "editor":
        raise AccountError("An admin needs the editor role too.")
    temporary = temporary_password()
    with db.write_lock(conn):
        if find_by_email(conn, email):
            raise AccountError(f"There's already an account for {email}.", 409)
        user_id = _insert(conn, name, email, role, is_admin, temporary, True, created_by)
    return public(get_user(conn, user_id)), temporary


def _other_active_admins(conn, user_id) -> int:
    return conn.execute("SELECT COUNT(*) FROM users WHERE is_admin = 1 AND disabled = 0 AND id != ?",
                        (user_id,)).fetchone()[0]


def update_user(conn, actor_id, user_id, name=None, role=None, is_admin=None, disabled=None) -> dict:
    """An admin changes someone's name, role, admin tick or whether their
    account is turned off. There's always at least one admin left."""
    with db.write_lock(conn):
        user = get_user(conn, user_id)
        if not user:
            raise AccountError("No such account.", 404)
        new_name = _clean_name(name) if name is not None else user["name"]
        new_role = role if role is not None else user["role"]
        new_admin = bool(is_admin) if is_admin is not None else bool(user["is_admin"])
        new_disabled = bool(disabled) if disabled is not None else bool(user["disabled"])
        if new_role not in ROLES:
            raise AccountError("The role is editor or viewer.")
        if new_admin and new_role != "editor":
            raise AccountError("An admin needs the editor role too.")
        if user_id == actor_id and new_disabled:
            raise AccountError("You can't turn off your own account.")
        was_admin = bool(user["is_admin"]) and not user["disabled"]
        if was_admin and (not new_admin or new_disabled) and not _other_active_admins(conn, user_id):
            raise AccountError("Keep at least one admin - make someone else an admin first.", 409)
        conn.execute("UPDATE users SET name = ?, role = ?, is_admin = ?, disabled = ? WHERE id = ?",
                     (new_name, new_role, int(new_admin), int(new_disabled), user_id))
        if new_disabled:
            conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
    return public(get_user(conn, user_id))


def reset_password(conn, user_id) -> str:
    """A forgotten password: a new one-time password, and every browser
    they're signed in on signed out."""
    temporary = temporary_password()
    with db.write_lock(conn):
        if not get_user(conn, user_id):
            raise AccountError("No such account.", 404)
        conn.execute("UPDATE users SET password_hash = ?, must_change_password = 1 WHERE id = ?",
                     (hash_password(temporary), user_id))
        conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
    return temporary


def set_own_password(conn, user_id, new_password, current_password=None, keep_token=None) -> None:
    """Someone choosing their password: at first sign-in (no current one
    asked for), or from the app (`current_password` checked). Every other
    browser they're signed in on is signed out."""
    new_password = _check_new_password(new_password)
    with db.write_lock(conn):
        user = get_user(conn, user_id)
        if not user:
            raise AccountError("No such account.", 404)
        if current_password is not None and not check_password(current_password, user["password_hash"]):
            raise AccountError("Your current password isn't right.")
        conn.execute("UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
                     (hash_password(new_password), user_id))
        keep = _token_hash(keep_token) if keep_token else ""
        conn.execute("DELETE FROM user_sessions WHERE user_id = ? AND token_hash != ?", (user_id, keep))


def authenticate(conn, email, password) -> dict | None:
    """The account an email and password belong to, or None - for a wrong
    email, a wrong password and a turned-off account alike."""
    user = find_by_email(conn, email)
    if not user:
        check_password(password, _NOBODY)
        return None
    if not check_password(password, user["password_hash"]) or user["disabled"]:
        return None
    return user


# --- Sessions: a signed-in browser ---

def _token_hash(token: str) -> str:
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def start_session(conn, user_id) -> str:
    """Signs `user_id` in: returns the token for the browser's cookie."""
    token = secrets.token_urlsafe(32)
    now = _now()
    with db.write_lock(conn):
        conn.execute("DELETE FROM user_sessions WHERE expires_at < ?", (_iso(now),))
        conn.execute("INSERT INTO user_sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                     (_token_hash(token), user_id, _iso(now), _iso(now + timedelta(days=SESSION_DAYS))))
        conn.execute("UPDATE users SET last_sign_in_at = ? WHERE id = ?", (_iso(now), user_id))
    return token


def session_user(conn, token) -> dict | None:
    """The account a browser's session token is signed in as, or None
    (unknown, expired, or the account turned off)."""
    if not token:
        return None
    row = conn.execute(
        """SELECT u.*, s.expires_at AS session_expires_at FROM user_sessions s
           JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?""", (_token_hash(token),)).fetchone()
    if row is None:
        return None
    user = dict(row)
    if user.pop("session_expires_at") < _iso(_now()) or user["disabled"]:
        return None
    return user


def end_session(conn, token) -> None:
    if token:
        conn.execute("DELETE FROM user_sessions WHERE token_hash = ?", (_token_hash(token),))
        conn.commit()


# --- What a role may do ---

def refusal(user: dict, method: str, path: str) -> str | None:
    """Why `user` may not make this request, or None if they may. Main.py
    asks before every request - the app's own buttons follow the same rules,
    but it's this that holds."""
    if path.startswith("/api/users"):
        return None if user["is_admin"] else "Only an admin can manage accounts."
    # Outside /api/ are the sign-in pages (choosing your password, signing
    # out) - nothing there changes the library.
    if not path.startswith("/api/") or method in ("GET", "HEAD", "OPTIONS") or user["role"] == "editor":
        return None
    if (method, path) in VIEWER_WRITES:
        return None
    return "You can read the library but not change it - ask an admin for editor access."
