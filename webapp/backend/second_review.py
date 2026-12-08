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

With user accounts (accounts.py) the sender is whoever is signed in, the
second reviewer is picked from the editors, and only they - or an admin -
can check and decide; only the sender or an admin can cancel. Before
accounts, the emails and names here are what people typed. The app doesn't
send email either way: the frontend opens the sender's own email app with a
link to the check (`token`), or copies the link.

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

from . import accounts, convert, db, notifications, originals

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
    reviewer = accounts.get_user(conn, review["reviewer_user"]) if review.get("reviewer_user") else None
    requester = accounts.get_user(conn, review["requested_by_user"]) if review.get("requested_by_user") else None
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
        # The second reviewer's account name (None before accounts), and
        # what whoever is asking may do with it.
        "reviewer_name": reviewer["name"] if reviewer else None,
        "requested_by_email": requester["email"] if requester else None,  # for the news back
        "can_check": _check_refusal(review) is None,
        "can_cancel": _cancel_refusal(review) is None,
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


def _check_refusal(review: dict) -> ReviewError | None:
    """Why the person asking may not check or decide this request, or None:
    with accounts it's the second reviewer's (or an admin's) to do."""
    actor = accounts.current_user()
    if not actor or actor["is_admin"]:
        return None
    if review.get("reviewer_user"):
        if review["reviewer_user"] == actor["id"]:
            return None
    elif review["reviewer_email"].lower() == actor["email"]:  # sent before accounts
        return None
    return ReviewError(f"This second review is for {review['reviewer_email']} - only they or an admin "
                       "can check it.", 403)


def _cancel_refusal(review: dict) -> ReviewError | None:
    """Why the person asking may not cancel this request, or None: with
    accounts it's the sender's (or an admin's) to cancel."""
    actor = accounts.current_user()
    if not actor or actor["is_admin"] or not review.get("requested_by_user"):
        return None
    if review["requested_by_user"] == actor["id"]:
        return None
    return ReviewError(f"Only {review['requested_by'] or 'whoever sent it'} or an admin can cancel this "
                       "second review.", 403)


def blocker(conn, source_filename: str, total_pages: int) -> str | None:
    """Why the book can't be published yet because of its second review,
    or None - main.py's ready-for-publish and final Word export both ask."""
    review = latest(conn, source_filename, total_pages)
    if review and review["status"] == "waiting":
        return f"Waiting for the second review by {review['reviewer_email']}."
    if review and review["status"] == "sent_back":
        return "The second reviewer sent it back - fix the commented pages and send it again."
    return None


def request(conn, source_filename: str, total_pages: int, reviewer_email: str = "",
            requested_by: str = "", note: str = "", reviewer_user_id: int = None) -> dict:
    """Sends a book to a second reviewer - or, when it was sent back, sends
    it again (the same request, a new round). Unmarks it ready for publish:
    it isn't final until the second reviewer approves it.

    With accounts, the second reviewer is an editor's account
    (`reviewer_user_id`, or the account `reviewer_email` belongs to) other
    than the sender's, and the sender is whoever is signed in; before
    accounts, both are as typed."""
    actor = accounts.current_user()
    note = _text(note, MAX_NOTE, "note")
    if actor:
        reviewer = (accounts.get_user(conn, reviewer_user_id) if reviewer_user_id
                    else accounts.find_by_email(conn, reviewer_email))
        if not reviewer or reviewer["disabled"] or reviewer["role"] != "editor":
            raise ReviewError("Pick one of the editors to send it to.", 400)
        if reviewer["id"] == actor["id"]:
            raise ReviewError("Pick someone else - a second review is another pair of eyes.", 400)
        email, requested_by = reviewer["email"], actor["name"]
        reviewer_id, requester_id = reviewer["id"], actor["id"]
    else:
        email = str(reviewer_email or "").strip()
        if not _EMAIL_RE.match(email) or len(email) > MAX_NAME:
            raise ReviewError("That doesn't look like an email address.", 400)
        requested_by = _text(requested_by, MAX_NAME, "name")
        reviewer_id = requester_id = None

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
                       decision_note = '', decided_at = NULL, reviewer_user = ?, requested_by_user = ?,
                       decided_by_user = NULL
                   WHERE id = ?""", (email, requested_by, note, now, now, reviewer_id, requester_id,
                                     current["id"]))
            review_id = current["id"]
        else:
            review_id = conn.execute(
                """INSERT INTO second_reviews (source_filename, total_pages, token, reviewer_email,
                       requested_by, note, status, round, created_at, sent_at, updated_at,
                       reviewer_user, requested_by_user)
                   VALUES (?, ?, ?, ?, ?, ?, 'waiting', 1, ?, ?, ?, ?, ?)""",
                (source_filename, total_pages, secrets.token_urlsafe(16), email, requested_by, note,
                 now, now, now, reviewer_id, requester_id)).lastrowid
        db.set_ready_for_publish(conn, source_filename, total_pages, False, commit=False)
        if actor:
            again = bool(current and current["status"] == "sent_back")
            token = conn.execute("SELECT token FROM second_reviews WHERE id = ?", (review_id,)).fetchone()[0]
            notifications.notify(
                conn, reviewer_id, "second_review_request",
                (f"{actor['name']} sent {source_filename} back to you after fixing it" if again
                 else f"{actor['name']} sent you {source_filename} for a second review") + notifications.quote(note),
                actor_id=actor["id"], book=(source_filename, total_pages), token=token)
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
        refused = _check_refusal(review)
        if refused:
            raise refused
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
            db.update_document(conn, stored["id"], text, needs_review, commit=False,
                               edited=text != stored["markdown"], edited_by=accounts.current_user_id())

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
        checked_by = accounts.current_user_id() if checked else (None if checked is False else state["checked_by"])
        conn.execute(
            "UPDATE second_review_pages SET checked = ?, checked_hash = ?, comment = ?, updated_at = ?, "
            "checked_by = ? WHERE review_id = ? AND page_number = ?",
            (ticked, ticked_hash, state["comment"] if comment is None else comment, now, checked_by,
             review["id"], page_number))
        conn.execute("UPDATE second_reviews SET updated_at = ? WHERE id = ?", (now, review["id"]))
    return page(conn, token, page_number)


def decide(conn, token: str, decision: str, decided_by: str = "", note: str = "") -> dict:
    """The second reviewer's verdict on the whole book: "approved", or
    "sent_back" - which needs a comment on some page or a note, so reviewer 1
    knows what to fix, and flags each commented page "needs review"."""
    if decision not in ("approved", "sent_back"):
        raise ReviewError(f"Unknown decision {decision!r}", 400)
    actor = accounts.current_user()
    decided_by = actor["name"] if actor else _text(decided_by, MAX_NAME, "name")
    note = _text(note, MAX_NOTE, "note")
    with db.write_lock(conn):
        review = _by_token(conn, token)
        if review["status"] != "waiting":
            raise _closed(review)
        refused = _check_refusal(review)
        if refused:
            raise refused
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
                   updated_at = ?, decided_by_user = ?
               WHERE id = ?""",
            (decision, decided_by or review["reviewer_email"], note, now, now, accounts.current_user_id(),
             review["id"]))
        if actor:
            book = review["source_filename"]
            if decision == "approved":
                message = f"{actor['name']} approved the second review of {book} - it can be published"
            else:
                comments = sum(1 for s in _page_states(conn, review["id"]).values() if s["comment"])
                message = (f"{actor['name']} sent {book} back to you" +
                           (f" with {comments} comment{'s' if comments != 1 else ''} to fix" if comments else ""))
            notifications.notify(conn, review.get("requested_by_user"), f"second_review_{decision}",
                                 message + notifications.quote(note), actor_id=actor["id"],
                                 book=(book, review["total_pages"]), token=token)
    return summary(conn, _by_token(conn, token))


def cancel(conn, token: str) -> dict:
    """Reviewer 1 withdraws the request: publishing is unlocked again, and the
    comments and checks made so far stay on record."""
    with db.write_lock(conn):
        review = _by_token(conn, token)
        if review["status"] not in OPEN:
            raise _closed(review)
        refused = _cancel_refusal(review)
        if refused:
            raise refused
        conn.execute("UPDATE second_reviews SET status = 'cancelled', updated_at = ? WHERE id = ?",
                     (_now(), review["id"]))
        actor = accounts.current_user()
        if actor:
            book = (review["source_filename"], review["total_pages"])
            if review["status"] == "waiting":
                notifications.notify(conn, review.get("reviewer_user"), "second_review_cancelled",
                                     f"{actor['name']} cancelled the second review of {book[0]} - "
                                     "there's nothing to check now", actor_id=actor["id"], book=book, token=token)
            notifications.notify(conn, review.get("requested_by_user"), "second_review_cancelled",
                                 f"{actor['name']} cancelled your second review of {book[0]}",
                                 actor_id=actor["id"], book=book, token=token)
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
