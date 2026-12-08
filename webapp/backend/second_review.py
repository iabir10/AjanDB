"""
Second review: a book handed to someone else to double-check before it
counts as final - the "additional reviewer" step.

Reviewer 1 saves pages as usual (nothing is held back, so nothing can be
lost), then sends the book to a second reviewer by email. Until that
reviewer approves it, the book can't be marked ready for publish or
exported as the final Word file (see blocker()). The second reviewer goes
through it page by page - the scan beside the text - fixing small things
directly and leaving comments for bigger ones, then approves it or sends it
back. Sending back flags the commented pages "needs review" for reviewer 1,
who fixes them and sends the book again: the same request, a new round.

A tick holds for the text it was given to (checked_hash): a page changed
after it was checked - reviewer 1 fixing it, or any other edit - counts as
not checked again, so a new round asks for exactly the pages that changed,
and an approval always covers the text as it is.

There are no user accounts - everyone signs in with the one site password -
so the emails and names here are what people typed, not proof of who they
are. The app doesn't send email either: the frontend opens the sender's own
email app with a link to the check (`token`), or copies the link.

A request is a row in second_reviews, keyed to its book by
(source_filename, total_pages) like every book table, with the second
reviewer's progress per page in second_review_pages. A book's state is its
latest request's status:
  waiting    with the second reviewer
  sent_back  with reviewer 1, to fix the commented pages and send it again
  approved   checked - publishing is unlocked
  cancelled  withdrawn by reviewer 1 - publishing is unlocked
Each change of state happens under a write lock (BEGIN IMMEDIATE), so two
people pressing Send or Approve at the same moment can't both get through.
"""
import hashlib
import re
import secrets
from datetime import datetime, timezone

from . import convert, db, originals

OPEN = ("waiting", "sent_back")
MAX_NAME = 200
MAX_NOTE = 2000
MAX_COMMENT = 2000
_EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")


class ReviewError(Exception):
    """A request this refuses; `status` is the HTTP status main.py answers with."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value, limit: int, what: str) -> str:
    text = str(value or "").strip()
    if len(text) > limit:
        raise ReviewError(f"Keep the {what} under {limit} characters.", 400)
    return text


def _text_hash(markdown: str) -> str:
    """What a tick is for: the page's text, line endings aside."""
    return hashlib.sha256((markdown or "").replace("\r\n", "\n").encode("utf-8")).hexdigest()


def _conflict(page_number: int) -> ReviewError:
    # The frontend recognises this wording (see saveCheckPage in app.js).
    return ReviewError(f"Someone else changed page {page_number} since you opened it - "
                       "reload it to see their version.", 409)


def latest(conn, source_filename: str, total_pages: int) -> dict | None:
    """The book's latest request - its current state - or None."""
    row = conn.execute(
        "SELECT * FROM second_reviews WHERE source_filename = ? AND total_pages = ? "
        "ORDER BY id DESC LIMIT 1", (source_filename, total_pages)).fetchone()
    return dict(row) if row else None


def latest_by_book(conn) -> dict[tuple[str, int], dict]:
    """Every book's latest request, by (source_filename, total_pages) - for
    the library list, in one query."""
    rows = conn.execute(
        """SELECT r.* FROM second_reviews r
           WHERE r.id = (SELECT MAX(r2.id) FROM second_reviews r2
                         WHERE r2.source_filename = r.source_filename
                           AND r2.total_pages = r.total_pages)""").fetchall()
    return {(r["source_filename"], r["total_pages"]): dict(r) for r in rows}


def _by_token(conn, token: str) -> dict:
    row = conn.execute("SELECT * FROM second_reviews WHERE token = ?", (str(token),)).fetchone()
    if row is None:
        raise ReviewError("There's no second review at that link - it may have been for a book "
                          "that has since been deleted.", 404)
    return dict(row)


def _page_states(conn, review_id: int) -> dict[int, dict]:
    rows = conn.execute("SELECT * FROM second_review_pages WHERE review_id = ?", (review_id,)).fetchall()
    return {r["page_number"]: dict(r) for r in rows}


def _state(states: dict[int, dict], stored: dict) -> dict:
    """A stored page's place in the request: checked only while its text is
    still the text that was ticked."""
    state = states.get(stored["page_number"], {})
    ticked = bool(state.get("checked"))
    # A tick from before ticks recorded their text ("") is taken as it stands.
    holds = ticked and state.get("checked_hash") in ("", _text_hash(stored["markdown"]))
    return {
        "checked": holds,
        # Ticked, then changed - reviewer 1 fixing it, say: to check again.
        "changed_since_check": ticked and not holds,
        "comment": state.get("comment", ""),
        "previous_comment": state.get("previous_comment", ""),
    }


def summary(conn, review: dict) -> dict:
    """What the app shows about a request: who, when, where it stands."""
    states = _page_states(conn, review["id"])
    pages = db.get_book_pages(conn, review["source_filename"], review["total_pages"])
    page_states = [_state(states, p) for p in pages]
    return {
        "token": review["token"],
        "source_filename": review["source_filename"],
        "total_pages": review["total_pages"],
        "status": review["status"],
        "round": review["round"],
        "reviewer_email": review["reviewer_email"],
        "requested_by": review["requested_by"],
        "note": review["note"],
        "created_at": review["created_at"],
        # When this round went to the second reviewer (updated_at moves on
        # with every page they save).
        "sent_at": review.get("sent_at") or review["created_at"],
        "updated_at": review["updated_at"],
        "decided_by": review["decided_by"],
        "decision_note": review["decision_note"],
        "decided_at": review["decided_at"],
        "pages_checked": sum(1 for s in page_states if s["checked"]),
        "pages_stored": len(pages),
        "comments": sum(1 for s in states.values() if s["comment"]),
    }


def _closed(review: dict) -> ReviewError:
    """Why a request no longer takes a second reviewer's changes."""
    by = review["decided_by"] or review["reviewer_email"]
    message = {
        "approved": f"This second review is finished - {by} approved it.",
        "sent_back": f"This second review was sent back to {review['requested_by'] or 'the first reviewer'} "
                     "to fix - it comes back here when they send it again.",
        "cancelled": "This second review was cancelled.",
    }.get(review["status"], "This second review isn't open.")
    return ReviewError(message, 409)


def blocker(conn, source_filename: str, total_pages: int) -> str | None:
    """Why the book can't be published yet because of its second review,
    or None - main.py's ready-for-publish and final Word export both ask."""
    review = latest(conn, source_filename, total_pages)
    if review and review["status"] == "waiting":
        return f"Waiting for the second review by {review['reviewer_email']}."
    if review and review["status"] == "sent_back":
        return "The second reviewer sent it back - fix the commented pages and send it again."
    return None


def request(conn, source_filename: str, total_pages: int, reviewer_email: str,
            requested_by: str = "", note: str = "") -> dict:
    """Sends a book to a second reviewer - or, when it was sent back, sends
    it again (the same request, a new round). Unmarks it ready for publish:
    it isn't final until the second reviewer approves it."""
    email = str(reviewer_email or "").strip()
    if not _EMAIL_RE.match(email) or len(email) > MAX_NAME:
        raise ReviewError("That doesn't look like an email address.", 400)
    requested_by = _text(requested_by, MAX_NAME, "name")
    note = _text(note, MAX_NOTE, "note")

    with db.write_lock(conn):
        if not db.get_book_pages(conn, source_filename, total_pages):
            raise ReviewError("Book not found", 404)
        now = _now()
        current = latest(conn, source_filename, total_pages)
        if current and current["status"] == "waiting":
            raise ReviewError(f"It's already waiting for {current['reviewer_email']} - cancel that first "
                              "to send it to someone else.", 409)
        if current and current["status"] == "sent_back":
            # Last round's comments stay readable, as "last time"; the new
            # round starts with none. Ticks stay - each holds for as long as
            # its page's text is what was checked.
            conn.execute("UPDATE second_review_pages SET previous_comment = comment, comment = '' "
                         "WHERE review_id = ?", (current["id"],))
            conn.execute(
                """UPDATE second_reviews SET status = 'waiting', round = round + 1, reviewer_email = ?,
                       requested_by = ?, note = ?, sent_at = ?, updated_at = ?, decided_by = '',
                       decision_note = '', decided_at = NULL
                   WHERE id = ?""", (email, requested_by, note, now, now, current["id"]))
            review_id = current["id"]
        else:
            review_id = conn.execute(
                """INSERT INTO second_reviews (source_filename, total_pages, token, reviewer_email,
                       requested_by, note, status, round, created_at, sent_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'waiting', 1, ?, ?, ?)""",
                (source_filename, total_pages, secrets.token_urlsafe(16), email, requested_by, note,
                 now, now, now)).lastrowid
        db.set_ready_for_publish(conn, source_filename, total_pages, False, commit=False)
    return summary(conn, dict(conn.execute("SELECT * FROM second_reviews WHERE id = ?",
                                           (review_id,)).fetchone()))


def view(conn, token: str) -> dict:
    """The request with every stored page's place in it, for the check screen."""
    review = _by_token(conn, token)
    pages = db.get_book_pages(conn, review["source_filename"], review["total_pages"])
    states = _page_states(conn, review["id"])
    stored = {p["page_number"] for p in pages}
    original = originals.load(review["source_filename"], review["total_pages"])
    return {
        **summary(conn, review),
        "pages": [{
            "page_number": p["page_number"],
            "doc_id": p["id"],
            "needs_review": bool(p["needs_review"]),
            "confidence": p["confidence"],
            **_state(states, p),
        } for p in pages],
        # Skipped in the review: nothing to check, but worth knowing.
        "missing_pages": [n for n in range(1, review["total_pages"] + 1) if n not in stored],
        "has_scans": bool(original and original.lower().endswith(".pdf")),
    }


def _stored_page(conn, review: dict, page_number: int) -> dict:
    for page in db.get_book_pages(conn, review["source_filename"], review["total_pages"]):
        if page["page_number"] == page_number:
            return page
    raise ReviewError(f"Page {page_number} isn't in the library.", 404)


def scan_png(source_filename: str, total_pages: int, page_number: int) -> bytes | None:
    """The page as scanned, drawn from the book's kept original - None when
    there's no PDF to draw it from (a text file, or a book from before
    originals were kept)."""
    path = originals.load(source_filename, total_pages)
    if not path or not path.lower().endswith(".pdf"):
        return None
    return convert.render_page_preview(path, page_number - 1)


def page(conn, token: str, page_number: int) -> dict:
    """One page as stored, with its place in the request (no scan - main.py
    adds that)."""
    review = _by_token(conn, token)
    stored = _stored_page(conn, review, page_number)
    return {
        "source_filename": review["source_filename"],
        "total_pages": review["total_pages"],
        "page_number": page_number,
        "doc_id": stored["id"],
        "markdown": stored["markdown"],
        "confidence": stored["confidence"],
        "needs_review": bool(stored["needs_review"]),
        **_state(_page_states(conn, review["id"]), stored),
    }


def check_page(conn, token: str, page_number: int, markdown: str = None, base_markdown: str = None,
               checked: bool = None, comment: str = None) -> dict:
    """The second reviewer's work on one page: their edit to its text, their
    comment for reviewer 1, and whether it's checked. Checking a page clears
    its "needs review" flag - the second reviewer has looked at it.

    `base_markdown` is the text they opened: an edit, or a tick, is refused
    if the page has changed since - they'd be overwriting, or vouching for,
    text they haven't seen."""
    if comment is not None:
        comment = _text(comment, MAX_COMMENT, "comment")
    with db.write_lock(conn):
        review = _by_token(conn, token)
        if review["status"] != "waiting":
            raise _closed(review)
        stored = _stored_page(conn, review, page_number)
        stale = base_markdown is not None and not db.same_text(base_markdown, stored["markdown"])
        text = stored["markdown"]
        if markdown is not None and not db.same_text(markdown, stored["markdown"]):
            if stale:
                raise _conflict(page_number)
            text = markdown
        elif checked and stale:
            raise _conflict(page_number)
        needs_review = False if checked else bool(stored["needs_review"])
        if text != stored["markdown"] or needs_review != bool(stored["needs_review"]):
            db.update_document(conn, stored["id"], text, needs_review, commit=False)

        now = _now()
        conn.execute("INSERT OR IGNORE INTO second_review_pages (review_id, page_number, updated_at) "
                     "VALUES (?, ?, ?)", (review["id"], page_number, now))
        state = _page_states(conn, review["id"])[page_number]
        if checked is None:
            # Their own fix to a page they'd checked keeps it checked.
            held = bool(state["checked"]) and state["checked_hash"] in ("", _text_hash(stored["markdown"]))
            ticked, ticked_hash = (1, _text_hash(text)) if held else (state["checked"], state["checked_hash"])
        else:
            ticked, ticked_hash = (1, _text_hash(text)) if checked else (0, "")
        conn.execute(
            "UPDATE second_review_pages SET checked = ?, checked_hash = ?, comment = ?, updated_at = ? "
            "WHERE review_id = ? AND page_number = ?",
            (ticked, ticked_hash, state["comment"] if comment is None else comment, now,
             review["id"], page_number))
        conn.execute("UPDATE second_reviews SET updated_at = ? WHERE id = ?", (now, review["id"]))
    return page(conn, token, page_number)


def decide(conn, token: str, decision: str, decided_by: str = "", note: str = "") -> dict:
    """The second reviewer's verdict on the whole book: "approved", or
    "sent_back" - which needs a comment on some page or a note, so reviewer 1
    knows what to fix, and flags each commented page "needs review"."""
    if decision not in ("approved", "sent_back"):
        raise ReviewError(f"Unknown decision {decision!r}", 400)
    decided_by = _text(decided_by, MAX_NAME, "name")
    note = _text(note, MAX_NOTE, "note")
    with db.write_lock(conn):
        review = _by_token(conn, token)
        if review["status"] != "waiting":
            raise _closed(review)
        if decision == "sent_back":
            commented = [n for n, s in _page_states(conn, review["id"]).items() if s["comment"]]
            if not commented and not note:
                raise ReviewError("Leave a comment on the pages to fix, or a note, so they know what "
                                  "to change.", 400)
            stored = {p["page_number"]: p for p in db.get_book_pages(
                conn, review["source_filename"], review["total_pages"])}
            for number in commented:
                if number in stored:
                    db.update_document(conn, stored[number]["id"], stored[number]["markdown"], True,
                                       commit=False)
            # Checked again once fixed.
            conn.execute("UPDATE second_review_pages SET checked = 0, checked_hash = '' "
                         "WHERE review_id = ? AND comment != ''", (review["id"],))
        now = _now()
        conn.execute(
            """UPDATE second_reviews SET status = ?, decided_by = ?, decision_note = ?, decided_at = ?,
                   updated_at = ?
               WHERE id = ?""",
            (decision, decided_by or review["reviewer_email"], note, now, now, review["id"]))
    return summary(conn, _by_token(conn, token))


def cancel(conn, token: str) -> dict:
    """Reviewer 1 withdraws the request: publishing is unlocked again, and the
    comments and checks made so far stay on record."""
    with db.write_lock(conn):
        review = _by_token(conn, token)
        if review["status"] not in OPEN:
            raise _closed(review)
        conn.execute("UPDATE second_reviews SET status = 'cancelled', updated_at = ? WHERE id = ?",
                     (_now(), review["id"]))
    return summary(conn, _by_token(conn, token))


def open_requests(conn) -> list[dict]:
    """Every request still open - with the second reviewer or sent back -
    newest first, for the Second reviews card on Data Store."""
    rows = conn.execute("SELECT * FROM second_reviews WHERE status IN ('waiting', 'sent_back') "
                        "ORDER BY updated_at DESC, id DESC").fetchall()
    return [summary(conn, dict(r)) for r in rows]


def comments_for_book(conn, source_filename: str, total_pages: int) -> dict[int, str]:
    """The second reviewer's comments on the book's pages while it's sent
    back - what reviewer 1 has to fix - by page number."""
    review = latest(conn, source_filename, total_pages)
    if not review or review["status"] != "sent_back":
        return {}
    return {n: s["comment"] for n, s in _page_states(conn, review["id"]).items() if s["comment"]}
