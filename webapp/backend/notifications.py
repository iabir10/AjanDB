"""
In-app notifications: what happened that someone needs to know, shown
under the bell in the header (the app sends no email - see second_review.py).

Who gets one, and for what:
  a second reviewer   a book sent to them to check, or sent again; a request
                      to them cancelled
  whoever sent it     their book approved, sent back, or cancelled by an admin
  a reviewer          their review taken over by someone else (Resume)
  anyone              an admin changing their role
Only with user accounts (accounts.py) - there's no one to tell before them -
and never someone about their own doing.

notify() writes inside the caller's transaction (second_review.py's write
lock, for one): the notification goes in with the change it's about, or not
at all. The browser asks for the list every minute or so; nothing is pushed.
"""
from datetime import datetime, timedelta, timezone

KEEP_DAYS = 90       # read ones older than this are cleared away
MAX_SHOWN = 30       # the most recent this many, under the bell
MAX_QUOTE = 140      # a note quoted in a notification, at most


def quote(note) -> str:
    """`: “note”` for the end of a message - shortened - or ""."""
    text = " ".join(str(note or "").split())
    if not text:
        return ""
    return f": “{text[:MAX_QUOTE]}{'…' if len(text) > MAX_QUOTE else ''}”"


def notify(conn, user_id, kind: str, message: str, *, actor_id=None, book: tuple[str, int] | None = None,
           token: str | None = None) -> bool:
    """Leaves `message` for `user_id`; doesn't commit. False (nothing left)
    when there's no one to tell, or it's about their own doing."""
    if not user_id or user_id == actor_id:
        return False
    now = datetime.now(timezone.utc)
    conn.execute(
        """INSERT INTO notifications (user_id, kind, message, actor_id, source_filename, total_pages,
                                      token, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (user_id, kind, message, actor_id, book[0] if book else None, book[1] if book else None, token,
         now.isoformat(timespec="seconds")))
    conn.execute("DELETE FROM notifications WHERE user_id = ? AND read_at IS NOT NULL AND created_at < ?",
                 (user_id, (now - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")))
    return True


def for_user(conn, user_id) -> dict:
    """{unread, items}: the most recent MAX_SHOWN, newest first."""
    unread = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at IS NULL",
                          (user_id,)).fetchone()[0]
    rows = conn.execute(
        """SELECT n.*, u.name AS actor_name FROM notifications n LEFT JOIN users u ON u.id = n.actor_id
           WHERE n.user_id = ? ORDER BY n.id DESC LIMIT ?""", (user_id, MAX_SHOWN)).fetchall()
    return {"unread": unread, "items": [{
        "id": r["id"], "kind": r["kind"], "message": r["message"], "actor_name": r["actor_name"],
        "source_filename": r["source_filename"], "total_pages": r["total_pages"], "token": r["token"],
        "created_at": r["created_at"], "read": r["read_at"] is not None,
    } for r in rows]}


def mark_read(conn, user_id, ids=None) -> int:
    """Marks `ids` (all, when None) of this user's notifications read."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if ids is None:
        cur = conn.execute("UPDATE notifications SET read_at = ? WHERE user_id = ? AND read_at IS NULL",
                           (now, user_id))
    else:
        ids = [int(i) for i in ids][:500]
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        cur = conn.execute(f"UPDATE notifications SET read_at = ? WHERE user_id = ? AND read_at IS NULL "
                           f"AND id IN ({marks})", (now, user_id, *ids))
    conn.commit()
    return cur.rowcount
