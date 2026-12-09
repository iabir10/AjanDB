"""
SQLite storage for uploaded documents, with full-text search via FTS5.

Deliberately not a bigger database - the whole point of this layer is
"store markdown, search it by keyword" for a personal knowledge base, and
SQLite+FTS5 does that with zero infrastructure to run or operate.

One row is one CHUNK (roughly one page of source material), not one whole
uploaded file - a multi-page book becomes many rows sharing a
source_filename, so search/compile-a-book can point at the specific page
that matched instead of "somewhere in this 200-page file".

Schema note: this replaced an earlier one-row-per-file schema (filename +
markdown only). There's no migration for that - delete data/ajandb.sqlite3
and re-upload if you have an old database file; nothing here reads the old
column layout.
"""
import hashlib
import html
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from . import thai_search

DEFAULT_DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "ajandb.sqlite3"
)


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    # Resolved per call rather than as a default argument, so the test suite
    # can point every un-patched caller at a throwaway database (conftest.py).
    db_path = db_path or DEFAULT_DB_PATH
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    # The search index's triggers call this (see _ensure_search_index): every
    # connection that writes pages must come from here.
    conn.create_function("thai_index_form", 1, thai_search.index_form, deterministic=True)
    conn.create_function("search_text", 1, thai_search.flow, deterministic=True)
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_filename TEXT NOT NULL,
            source_type TEXT NOT NULL,
            page_number INTEGER NOT NULL DEFAULT 1,
            total_pages INTEGER NOT NULL DEFAULT 1,
            uploaded_at TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Uncategorized',
            markdown TEXT NOT NULL,
            confidence REAL,
            needs_review INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS book_flags (
            source_filename TEXT NOT NULL,
            total_pages INTEGER NOT NULL,
            ready_for_publish INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (source_filename, total_pages)
        );

        CREATE TABLE IF NOT EXISTS book_labels (
            source_filename TEXT NOT NULL,
            total_pages INTEGER NOT NULL,
            label_key TEXT NOT NULL,
            label_value TEXT NOT NULL,
            PRIMARY KEY (source_filename, total_pages, label_key)
        );

        -- Serves the "latest row per page" lookups (browsing and search).
        CREATE INDEX IF NOT EXISTS documents_page_version ON documents
            (source_filename, total_pages, page_number, uploaded_at, id);

        -- Which file content each (source_filename, total_pages) book key
        -- belongs to - see claim_book_name().
        CREATE TABLE IF NOT EXISTS book_sources (
            source_filename TEXT NOT NULL,
            total_pages INTEGER NOT NULL,
            content_sha256 TEXT NOT NULL,
            PRIMARY KEY (source_filename, total_pages)
        );

        CREATE TABLE IF NOT EXISTS qna_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_filename TEXT NOT NULL,
            total_pages INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS qna_pages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL,
            page_number INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            confidence TEXT,
            text TEXT NOT NULL DEFAULT '',
            clean TEXT NOT NULL DEFAULT '',
            fixes TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            ai_json TEXT,
            error TEXT,
            reviewed_at TEXT,
            UNIQUE (document_id, page_number)
        );

        -- A book sent to a second reviewer to double-check (see
        -- second_review.py): one row per request, the book's latest one
        -- being its current state. Keyed like every book table.
        CREATE TABLE IF NOT EXISTS second_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_filename TEXT NOT NULL,
            total_pages INTEGER NOT NULL,
            token TEXT NOT NULL UNIQUE,
            reviewer_email TEXT NOT NULL,
            requested_by TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'waiting',
            round INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            sent_at TEXT,
            updated_at TEXT NOT NULL,
            decided_by TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            decided_at TEXT
        );
        CREATE INDEX IF NOT EXISTS second_reviews_book ON second_reviews
            (source_filename, total_pages, id);

        -- The second reviewer's progress through a request's pages. A tick
        -- holds for the text it was given to (checked_hash).
        CREATE TABLE IF NOT EXISTS second_review_pages (
            review_id INTEGER NOT NULL,
            page_number INTEGER NOT NULL,
            checked INTEGER NOT NULL DEFAULT 0,
            checked_hash TEXT NOT NULL DEFAULT '',
            comment TEXT NOT NULL DEFAULT '',
            previous_comment TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (review_id, page_number)
        );

        -- User accounts (see accounts.py): once the first exists, everyone
        -- signs in as themselves. Passwords as scrypt hashes; a signed-in
        -- browser's session token kept only as its SHA-256.
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'viewer',
            is_admin INTEGER NOT NULL DEFAULT 0,
            password_hash TEXT NOT NULL,
            must_change_password INTEGER NOT NULL DEFAULT 1,
            disabled INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            created_by INTEGER,
            last_sign_in_at TEXT
        );
        CREATE TABLE IF NOT EXISTS user_sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );

        -- In-app notifications (see notifications.py): what happened that
        -- someone needs to know - a book sent to them to check, theirs
        -- approved or sent back. The app sends no email.
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            message TEXT NOT NULL,
            actor_id INTEGER,
            source_filename TEXT,
            total_pages INTEGER,
            token TEXT,
            created_at TEXT NOT NULL,
            read_at TEXT
        );
        CREATE INDEX IF NOT EXISTS notifications_user ON notifications (user_id, id);
        """
    )
    # Added after the first release: which provider/model reads a QnA
    # document's slips (NULL on older documents = Claude Opus 5.5, the only
    # model QnA used before it had a picker).
    _add_missing_columns(conn, "qna_documents", {"provider": "TEXT", "model": "TEXT"})
    # Second review (2026-12-06), for a database whose tables were made before
    # these two columns were.
    _add_missing_columns(conn, "second_reviews", {"sent_at": "TEXT"})
    _add_missing_columns(conn, "second_review_pages", {"checked_hash": "TEXT NOT NULL DEFAULT ''"})
    # Who did what (accounts, 2026-12-08) - user ids, NULL for work done
    # before accounts or with none set up. A page: who saved it, who approved
    # it in a page-by-page review, who last corrected it since.
    _add_missing_columns(conn, "documents", {
        "added_by": "INTEGER", "reviewed_by": "INTEGER", "reviewed_at": "TEXT",
        "edited_by": "INTEGER", "edited_at": "TEXT"})
    _add_missing_columns(conn, "book_flags", {"ready_by": "INTEGER", "ready_at": "TEXT"})
    _add_missing_columns(conn, "qna_pages", {"reviewed_by": "INTEGER"})
    _add_missing_columns(conn, "second_reviews", {
        "requested_by_user": "INTEGER", "reviewer_user": "INTEGER", "decided_by_user": "INTEGER"})
    _add_missing_columns(conn, "second_review_pages", {"checked_by": "INTEGER"})
    # 1: the page keeps the scan's printed lines (read from a PDF since
    # 2026-12-09) - the book's outputs join them into paragraphs (page_text.py).
    _add_missing_columns(conn, "documents", {"lines_kept": "INTEGER NOT NULL DEFAULT 0"})
    conn.commit()
    _ensure_search_index(conn)


# PRAGMA user_version: 1 = the search index splits Thai into words (2026-12-08);
# 2 = and joins a page's printed lines first (pages keep the scan's lines, 2026-12-09).
_SEARCH_INDEX_VERSION = 2


def _ensure_search_index(conn: sqlite3.Connection) -> None:
    """The full-text index search() uses: a copy of every page's text (and
    name and category) with Thai split into words - see thai_search.py for
    why. Kept in step with `documents` by triggers, which re-split a page
    only when its text, name or category changes (not when, say, its
    "needs review" flag does).

    It replaced documents_fts, which indexed the text as stored and so
    could find no Thai word inside a sentence. A database from before is
    re-indexed once, on its first connection after the update (a few
    milliseconds a page)."""
    conn.execute(f"""CREATE VIRTUAL TABLE IF NOT EXISTS documents_search USING fts5(
        source_filename, markdown, category, tokenize = "{thai_search.TOKENIZER}")""")
    conn.executescript("""
        CREATE TRIGGER IF NOT EXISTS documents_search_ai AFTER INSERT ON documents BEGIN
            INSERT INTO documents_search(rowid, source_filename, markdown, category)
            VALUES (new.id, thai_index_form(new.source_filename), thai_index_form(new.markdown),
                    thai_index_form(new.category));
        END;
        CREATE TRIGGER IF NOT EXISTS documents_search_ad AFTER DELETE ON documents BEGIN
            DELETE FROM documents_search WHERE rowid = old.id;
        END;
        CREATE TRIGGER IF NOT EXISTS documents_search_au
        AFTER UPDATE OF source_filename, markdown, category ON documents BEGIN
            DELETE FROM documents_search WHERE rowid = old.id;
            INSERT INTO documents_search(rowid, source_filename, markdown, category)
            VALUES (new.id, thai_index_form(new.source_filename), thai_index_form(new.markdown),
                    thai_index_form(new.category));
        END;
    """)
    if conn.execute("PRAGMA user_version").fetchone()[0] >= _SEARCH_INDEX_VERSION:
        return
    with write_lock(conn):
        if conn.execute("PRAGMA user_version").fetchone()[0] >= _SEARCH_INDEX_VERSION:
            return  # another connection rebuilt it meanwhile
        for name in ("documents_ai", "documents_ad", "documents_au"):
            conn.execute(f"DROP TRIGGER IF EXISTS {name}")
        conn.execute("DROP TABLE IF EXISTS documents_fts")
        conn.execute("DELETE FROM documents_search")
        conn.execute(
            """INSERT INTO documents_search(rowid, source_filename, markdown, category)
               SELECT id, thai_index_form(source_filename), thai_index_form(markdown), thai_index_form(category)
               FROM documents""")
        conn.execute(f"PRAGMA user_version = {_SEARCH_INDEX_VERSION}")


def _add_missing_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]):
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, declaration in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


def _book_has_rows(conn: sqlite3.Connection, source_filename: str, total_pages: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM documents WHERE source_filename = ? AND total_pages = ? LIMIT 1",
        (source_filename, total_pages),
    ).fetchone() is not None


def _numbered_name(source_filename: str, n: int) -> str:
    if n == 1:
        return source_filename
    stem, ext = os.path.splitext(source_filename)
    return f"{stem} ({n}){ext}"


def claim_book_name(conn: sqlite3.Connection, source_filename: str, total_pages: int,
                    content_sha256: str, legacy_sha256=None) -> str:
    """Returns the name a file's pages should be stored under, so that one
    (source_filename, total_pages) book key only ever holds one file's content.

    A book is identified by that pair throughout this app (see list_books()),
    so two *different* files that share a name and page count - two
    unrelated 10-page "notes.pdf" - used to merge into one book: labels,
    approval and the retained original shared, and pages from both mixed.
    Now the first claims "notes.pdf"; a different file gets "notes (2).pdf",
    and so on. The *same* file (same SHA-256) gets its existing name back,
    so re-uploading a file still replaces that book's pages as before.

    Books stored before this table existed have no recorded hash.
    `legacy_sha256(name)`, if given, returns the hash of whatever file is
    known to back that name (a retained original, a resumable review
    source), or None; a name with pages but no known content is treated as
    a different file - an extra "(2)" book is visible and deletable, while
    a wrong merge silently mixes two documents. With `legacy_sha256`, a
    claim that has neither pages nor a stored file behind it is stale and
    gets reused.

    Runs as one IMMEDIATE transaction, so two uploads racing for the same
    name can't both claim it."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        n = 1
        while True:
            candidate = _numbered_name(source_filename, n)
            n += 1
            row = conn.execute(
                "SELECT content_sha256 FROM book_sources WHERE source_filename = ? AND total_pages = ?",
                (candidate, total_pages),
            ).fetchone()
            if row is not None:
                if row["content_sha256"] == content_sha256:
                    break
                if (legacy_sha256 is not None and legacy_sha256(candidate) is None
                        and not _book_has_rows(conn, candidate, total_pages)):
                    # A stale claim - no pages and no stored file behind it
                    # (e.g. an upload that failed before saving anything).
                    conn.execute(
                        "UPDATE book_sources SET content_sha256 = ? "
                        "WHERE source_filename = ? AND total_pages = ?",
                        (content_sha256, candidate, total_pages),
                    )
                    break
                continue
            known = legacy_sha256(candidate) if legacy_sha256 else None
            if known is not None and known != content_sha256:
                continue
            if known is None and _book_has_rows(conn, candidate, total_pages):
                continue
            conn.execute(
                "INSERT INTO book_sources (source_filename, total_pages, content_sha256) VALUES (?, ?, ?)",
                (candidate, total_pages, content_sha256),
            )
            break
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return candidate


def file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def insert_chunks(conn: sqlite3.Connection, source_filename: str, source_type: str,
                   category: str, chunks: list[dict], total_pages: int | None = None,
                   added_by: int | None = None, reviewed: bool = False) -> list[int]:
    """`chunks`: [{"page_number", "markdown", "confidence", "needs_review"}, ...]
    (see backend/convert.py). All chunks from one upload share source_filename,
    source_type, category and uploaded_at.

    `total_pages` defaults to len(chunks) (the normal single-upload case).
    Pass it explicitly when inserting a source file's chunks in more than one
    batch - e.g. scripts/chunked_upload.py processing a large book a few
    pages at a time - so every batch reports the true total instead of just
    its own slice's size.

    `added_by`: the account saving them (None before accounts). `reviewed`:
    approved by that person in a page-by-page review, so they're also
    recorded as its reviewer."""
    uploaded_at = datetime.now(timezone.utc).isoformat()
    if total_pages is None:
        total_pages = len(chunks)
    ids = []
    for chunk in chunks:
        cur = conn.execute(
            """
            INSERT INTO documents
                (source_filename, source_type, page_number, total_pages,
                 uploaded_at, category, markdown, confidence, needs_review,
                 added_by, reviewed_by, reviewed_at, lines_kept)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (source_filename, source_type, chunk["page_number"], total_pages,
             uploaded_at, category, chunk["markdown"], chunk.get("confidence"),
             int(bool(chunk.get("needs_review"))), added_by,
             added_by if reviewed else None, uploaded_at if reviewed else None,
             int(bool(chunk.get("lines_kept")))),
        )
        ids.append(cur.lastrowid)
    conn.commit()
    return ids


def get_document(conn: sqlite3.Connection, doc_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    return dict(row) if row else None


def update_document(conn: sqlite3.Connection, doc_id: int, markdown: str, needs_review: bool,
                    commit: bool = True, edited: bool = False, edited_by: int | None = None) -> bool:
    """Overwrites one saved page's markdown and needs_review flag in place -
    for correcting a page from the Data Search tab after it's already been
    saved (a typo noticed later, or a "needs review" page that's now been
    checked), as opposed to insert_chunks()'s original-conversion path or a
    full re-upload's latest-row-wins dedup (see _LATEST_PER_PAGE_CTE) -
    there's only ever one row for this exact page to correct, so an
    in-place UPDATE is simpler than inserting another superseding row.
    The documents_search_au trigger keeps the search index in sync
    automatically (see _ensure_search_index).
    Returns False if doc_id doesn't exist. `commit=False` leaves it to a
    caller's own transaction (second_review.py). `edited`: a correction,
    recorded as by `edited_by` (an account, or None before accounts) - not
    set for a flag changed on its own (a second reviewer sending it back)."""
    if edited:
        cur = conn.execute(
            "UPDATE documents SET markdown = ?, needs_review = ?, edited_by = ?, edited_at = ? WHERE id = ?",
            (markdown, int(bool(needs_review)), edited_by, datetime.now(timezone.utc).isoformat(), doc_id),
        )
    else:
        cur = conn.execute(
            "UPDATE documents SET markdown = ?, needs_review = ? WHERE id = ?",
            (markdown, int(bool(needs_review)), doc_id),
        )
    if commit:
        conn.commit()
    return cur.rowcount > 0


def list_documents(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, source_filename, source_type, page_number, total_pages,
               uploaded_at, category, confidence, needs_review
        FROM documents ORDER BY id DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


_LATEST_PER_PAGE_CTE = """
    WITH latest_per_page AS (
        SELECT d.* FROM documents d
        WHERE d.id = (
            SELECT d2.id FROM documents d2
            WHERE d2.source_filename = d.source_filename
              AND d2.total_pages = d.total_pages
              AND d2.page_number = d.page_number
            ORDER BY d2.uploaded_at DESC, d2.id DESC
            LIMIT 1
        )
    )
"""
# Re-running an upload for the same page (e.g. scripts/chunked_upload.py
# without --resume, or just re-uploading the same file) inserts a second row
# for that page rather than overwriting the first - documented elsewhere as
# an accepted limitation of the raw chunk store. Browsing/exporting a "book"
# should still show its *current* pages once each, though, not double-count
# or repeat a page that happens to exist twice - so both queries below
# collapse to the most-recently-uploaded row per (source_filename,
# total_pages, page_number) before doing anything else with the rows.


def list_books(conn: sqlite3.Connection) -> list[dict]:
    """Groups chunks into "books" for browsing - one entry per uploaded
    source file, whether it needed conversion (a scanned PDF) or was stored
    as-is (.txt/.md/.docx). The schema has no real book/upload id, and
    can't: chunked_upload.py and the page-by-page review flow each insert
    one source file's chunks across many separate insert_chunks() calls (one
    per batch or even per page), so every chunk gets its own `uploaded_at` -
    grouping by that would show a 28-page reviewed book as 28 "books".
    (source_filename, total_pages) is stable across all of those calls for
    one logical upload instead, since every insert for the same file is
    told the file's true total page count - so it's used as the group key,
    with the group's lowest row id serving as a lightweight "book id" for
    get_book_chunks()/export. Two different files that share both a
    filename and a page count can't merge into one entry: every ingest path
    claims its name through claim_book_name() first, which gives a second,
    different file "name (2).ext" instead.

    `ready_for_publish` comes from the separate book_flags table (see
    set_ready_for_publish()) keyed the same way, defaulting to 0/false for
    a book that's never had the flag touched.

    `labels` is a {key: value} dict from the separate book_labels table
    (see set_book_label()), keyed the same way, defaulting to {} for a book
    with none set. Fetched as one extra query covering every book here
    rather than joined into the main query or looked up per book, since
    SQLite has no portable tuple-IN and a personal knowledge base's label
    table is small enough that grouping in Python is simpler than either."""
    rows = conn.execute(
        _LATEST_PER_PAGE_CTE
        + """
        SELECT MIN(latest_per_page.id) AS id, latest_per_page.source_filename,
               latest_per_page.source_type, latest_per_page.total_pages,
               MAX(latest_per_page.category) AS category,
               COUNT(*) AS pages_stored,
               SUM(latest_per_page.needs_review) AS needs_review_count,
               AVG(latest_per_page.confidence) AS avg_confidence,
               MIN(latest_per_page.uploaded_at) AS first_uploaded_at,
               MAX(latest_per_page.uploaded_at) AS last_uploaded_at,
               COALESCE(MAX(book_flags.ready_for_publish), 0) AS ready_for_publish,
               MAX(book_flags.ready_by) AS ready_by,
               MAX(book_flags.ready_at) AS ready_at
        FROM latest_per_page
        LEFT JOIN book_flags
            ON book_flags.source_filename = latest_per_page.source_filename
           AND book_flags.total_pages = latest_per_page.total_pages
        GROUP BY latest_per_page.source_filename, latest_per_page.total_pages
        ORDER BY last_uploaded_at DESC
        """
    ).fetchall()
    books = [dict(r) for r in rows]

    labels_by_book: dict[tuple[str, int], dict[str, str]] = {}
    for r in conn.execute(
        "SELECT source_filename, total_pages, label_key, label_value FROM book_labels"
    ).fetchall():
        labels_by_book.setdefault((r["source_filename"], r["total_pages"]), {})[
            r["label_key"]] = r["label_value"]
    for book in books:
        book["labels"] = labels_by_book.get((book["source_filename"], book["total_pages"]), {})

    return books


def book_reviewers(conn: sqlite3.Connection) -> dict[tuple[str, int], list[dict]]:
    """Who reviewed each book's current pages: {(source_filename,
    total_pages): [{user_id, pages, last_at}, ...]}, most pages first. Pages
    reviewed before accounts (no user) aren't counted."""
    rows = conn.execute(
        _LATEST_PER_PAGE_CTE
        + """
        SELECT source_filename, total_pages, reviewed_by AS user_id, COUNT(*) AS pages,
               MAX(reviewed_at) AS last_at
        FROM latest_per_page
        WHERE reviewed_by IS NOT NULL
        GROUP BY source_filename, total_pages, reviewed_by
        ORDER BY pages DESC, last_at DESC
        """
    ).fetchall()
    found: dict[tuple[str, int], list[dict]] = {}
    for r in rows:
        found.setdefault((r["source_filename"], r["total_pages"]), []).append(
            {"user_id": r["user_id"], "pages": r["pages"], "last_at": r["last_at"]})
    return found


def get_book_identity(conn: sqlite3.Connection, book_id: int) -> tuple[str, int] | None:
    """Resolves a book_id (from list_books()) to the (source_filename,
    total_pages) pair that actually identifies it - the same anchor lookup
    get_book_chunks()/delete_book() each need, factored out so callers that
    only want the identity (e.g. main.py's resume/ready-for-publish
    endpoints) don't have to fetch every chunk just to get it."""
    row = conn.execute(
        "SELECT source_filename, total_pages FROM documents WHERE id = ?", (book_id,)
    ).fetchone()
    return (row["source_filename"], row["total_pages"]) if row else None


def set_ready_for_publish(conn: sqlite3.Connection, source_filename: str,
                           total_pages: int, ready: bool, commit: bool = True,
                           user_id: int | None = None) -> None:
    """Marks the book ready for publish or not; `user_id` is who marked it
    (kept while it's marked, with when)."""
    ready_at = datetime.now(timezone.utc).isoformat() if ready else None
    conn.execute(
        """
        INSERT INTO book_flags (source_filename, total_pages, ready_for_publish, ready_by, ready_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT (source_filename, total_pages)
        DO UPDATE SET ready_for_publish = excluded.ready_for_publish,
                      ready_by = excluded.ready_by, ready_at = excluded.ready_at
        """,
        (source_filename, total_pages, int(bool(ready)), user_id if ready else None, ready_at),
    )
    if commit:
        conn.commit()


def get_ready_for_publish(conn: sqlite3.Connection, source_filename: str, total_pages: int) -> bool:
    row = conn.execute(
        "SELECT ready_for_publish FROM book_flags WHERE source_filename = ? AND total_pages = ?",
        (source_filename, total_pages),
    ).fetchone()
    return bool(row and row["ready_for_publish"])


def set_book_label(conn: sqlite3.Connection, source_filename: str, total_pages: int,
                    key: str, value: str) -> None:
    """Sets (or overwrites) one label on a book. There's no fixed set of
    keys - the frontend suggests a few common ones (publish date, media
    type, content, author/publisher) but any key is accepted, since the
    whole point is letting a user tag a book however they find useful."""
    conn.execute(
        """
        INSERT INTO book_labels (source_filename, total_pages, label_key, label_value)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (source_filename, total_pages, label_key)
        DO UPDATE SET label_value = excluded.label_value
        """,
        (source_filename, total_pages, key, value),
    )
    conn.commit()


def delete_book_label(conn: sqlite3.Connection, source_filename: str, total_pages: int,
                       key: str) -> None:
    conn.execute(
        "DELETE FROM book_labels WHERE source_filename = ? AND total_pages = ? AND label_key = ?",
        (source_filename, total_pages, key),
    )
    conn.commit()


def get_book_labels(conn: sqlite3.Connection, source_filename: str, total_pages: int) -> dict[str, str]:
    rows = conn.execute(
        "SELECT label_key, label_value FROM book_labels WHERE source_filename = ? AND total_pages = ?",
        (source_filename, total_pages),
    ).fetchall()
    return {r["label_key"]: r["label_value"] for r in rows}


def delete_book(conn: sqlite3.Connection, book_id: int) -> int:
    """Deletes every chunk (all rows, not just the latest-per-page ones -
    including any stray duplicate rows from a re-upload, see
    _LATEST_PER_PAGE_CTE's comment) belonging to the book `book_id`
    identifies, plus its book_flags and book_labels rows if any. Returns
    how many document rows were deleted (0 if book_id didn't match
    anything). Does not touch data/images/, data/sources/, or
    data/originals/ - images may be shared by content hash with another
    book, and the other two have their own lifecycles (see main.py's
    delete_book endpoint, which calls sources.delete()/originals.delete()
    itself once this returns)."""
    identity = get_book_identity(conn, book_id)
    if not identity:
        return 0
    source_filename, total_pages = identity
    cur = conn.execute(
        "DELETE FROM documents WHERE source_filename = ? AND total_pages = ?",
        (source_filename, total_pages),
    )
    conn.execute(
        "DELETE FROM book_flags WHERE source_filename = ? AND total_pages = ?",
        (source_filename, total_pages),
    )
    conn.execute(
        "DELETE FROM book_labels WHERE source_filename = ? AND total_pages = ?",
        (source_filename, total_pages),
    )
    conn.execute(  # its second reviews: their page progress, then the requests
        """DELETE FROM second_review_pages WHERE review_id IN (
               SELECT id FROM second_reviews WHERE source_filename = ? AND total_pages = ?)""",
        (source_filename, total_pages),
    )
    conn.execute(
        "DELETE FROM second_reviews WHERE source_filename = ? AND total_pages = ?",
        (source_filename, total_pages),
    )
    deleted = cur.rowcount
    conn.execute(  # frees the name for whatever file is uploaded under it next
        "DELETE FROM book_sources WHERE source_filename = ? AND total_pages = ?",
        (source_filename, total_pages),
    )
    conn.commit()
    return deleted


def get_book_chunks(conn: sqlite3.Connection, book_id: int) -> list[dict] | None:
    """`book_id` is the `id` field from list_books() (that group's lowest
    row id, not a real book id column - see list_books()'s docstring).
    Returns the current chunk for each page sharing that row's
    (source_filename, total_pages), ordered by page number, or None if
    book_id doesn't match any row."""
    identity = get_book_identity(conn, book_id)
    if not identity:
        return None
    return get_book_pages(conn, *identity)


def get_book_pages(conn: sqlite3.Connection, source_filename: str, total_pages: int) -> list[dict]:
    """The current row of each stored page of the book (source_filename,
    total_pages) identifies, by page number - [] when it has none."""
    rows = conn.execute(
        _LATEST_PER_PAGE_CTE
        + """
        SELECT * FROM latest_per_page
        WHERE source_filename = ? AND total_pages = ?
        ORDER BY page_number
        """,
        (source_filename, total_pages),
    ).fetchall()
    return [dict(r) for r in rows]


@contextmanager
def write_lock(conn: sqlite3.Connection):
    """A check and the writes it allows, as one transaction nobody else can
    write in meanwhile (BEGIN IMMEDIATE: another writer waits its turn). For
    saves that must not overwrite what someone else saved a moment earlier -
    see second_review.py and main.py's page save."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def same_text(a: str, b: str) -> bool:
    """Whether two versions of a page's text are the same, line endings
    aside (a browser's text box gives back \\n where \\r\\n went in) - how a
    save tells whether someone else changed the page since it was opened."""
    return (a or "").replace("\r\n", "\n") == (b or "").replace("\r\n", "\n")


def get_saved_page_before(conn: sqlite3.Connection, source_filename: str, total_pages: int,
                          before: int) -> dict | None:
    """The current row of the last page of a book saved before page `before`
    - skipped pages have no row, so it may be further back - or None. Lets a
    reviewer go back to a page approved by mistake (review.saved_page)."""
    row = conn.execute(
        _LATEST_PER_PAGE_CTE
        + """
        SELECT * FROM latest_per_page
        WHERE source_filename = ? AND total_pages = ? AND page_number < ?
        ORDER BY page_number DESC LIMIT 1
        """,
        (source_filename, total_pages, before),
    ).fetchone()
    return dict(row) if row else None


def _sanitize_fts_query(query: str) -> tuple[str, list[str]]:
    """The FTS5 MATCH expression for a search, and its Thai pieces.

    Each space-separated piece is quoted, so punctuation or FTS5 syntax
    characters typed (", *, -, ...) can't break the query, and the pieces
    are ORed - broad recall is the right default for "does any file mention
    this topic", and for feeding the book compiler. A piece with Thai in it
    is split into words the way the index was (thai_search.query_terms) and
    looked up as those words in that order - a phrase - with the last word
    also matching as a beginning (สมา finds สมาธิ)."""
    parts, thai = [], []
    for piece in (t for t in query.replace('"', " ").split() if t):
        terms = thai_search.query_terms(piece)
        if not terms:
            continue
        if thai_search.has_thai(piece):
            thai.append(piece)
            parts.append('"' + " ".join(terms) + '"*')
        else:
            parts.append('"' + " ".join(terms) + '"')
    return (" OR ".join(parts) if parts else '""'), thai


# Private-use code points FTS5's snippet() wraps each match in, swapped for
# real <mark> tags only after the surrounding document text is HTML-escaped.
# Asking snippet() for '<mark>' directly would leave whatever markup the
# document itself contains (an uploaded file's literal `<img onerror=...>`)
# live in the result the frontend renders as HTML.
_SNIPPET_OPEN = ""
_SNIPPET_CLOSE = ""


def _snippet_to_html(raw: str | None) -> str:
    """Escapes an FTS5 snippet for HTML, keeping only its match highlights as
    <mark> elements - the one piece of markup `snippet` is documented to carry."""
    escaped = html.escape(raw or "", quote=True)
    return escaped.replace(_SNIPPET_OPEN, "<mark>").replace(_SNIPPET_CLOSE, "</mark>")


_RESULT_COLUMNS = """documents.id, documents.source_filename, documents.source_type,
               documents.page_number, documents.total_pages, documents.uploaded_at,
               documents.category, documents.confidence, documents.needs_review"""

# Current pages only: a page re-uploaded since (see _LATEST_PER_PAGE_CTE)
# keeps its old row, and that superseded text must not come back through
# search or content generation.
_CURRENT_PAGE_ONLY = """NOT EXISTS (
              SELECT 1 FROM documents newer
              WHERE newer.source_filename = documents.source_filename
                AND newer.total_pages = documents.total_pages
                AND newer.page_number = documents.page_number
                AND (newer.uploaded_at > documents.uploaded_at
                     OR (newer.uploaded_at = documents.uploaded_at AND newer.id > documents.id))
          )"""


def _plain_snippet(text: str, pieces: list[str], before: int = 40, after: int = 90) -> str:
    """An excerpt around the first place any of `pieces` occurs in `text`,
    HTML-escaped with that occurrence in <mark> - for a page found as plain
    text (see search) rather than through the index."""
    found = [(text.find(p), p) for p in pieces if p and text.find(p) >= 0]
    if not found:
        return html.escape(text[:before + after])
    at, piece = min(found)
    start, end = max(0, at - before), min(len(text), at + len(piece) + after)
    return (("…" if start else "") + html.escape(text[start:at]) + "<mark>" + html.escape(piece) + "</mark>"
            + html.escape(text[at + len(piece):end]) + ("…" if end < len(text) else ""))


def search(conn: sqlite3.Connection, query: str, limit: int = 50) -> list[dict]:
    """Keyword search. Each result's `snippet` is safe-to-render HTML: the
    matched excerpt, escaped, with matches wrapped in <mark>.

    Words are found through the index (documents_search - Thai split into
    words, see thai_search.py), best matches first. A Thai piece of the
    search is also looked for as plain text, after those: the word splitter
    keeps a compound whole (ความอดทน is one word), so a search for part of
    one (อดทน), or for a word too short to stand alone in the dictionary's
    eyes, still finds it - Thai readers expect to find any run of letters."""
    if not query.strip():
        return []
    fts_query, thai_pieces = _sanitize_fts_query(query)
    rows = conn.execute(
        f"""
        SELECT {_RESULT_COLUMNS},
               snippet(documents_search, 1, ?, ?, '…', 12) AS snippet
        FROM documents_search
        JOIN documents ON documents.id = documents_search.rowid
        WHERE documents_search MATCH ?
          AND {_CURRENT_PAGE_ONLY}
        ORDER BY rank
        LIMIT ?
        """,
        (_SNIPPET_OPEN, _SNIPPET_CLOSE, fts_query, limit),
    ).fetchall()
    results = [dict(r) for r in rows]
    for r in results:
        r["snippet"] = _snippet_to_html((r["snippet"] or "").replace(thai_search.SEPARATOR, ""))

    if thai_pieces and len(results) < limit:
        seen = {r["id"] for r in results}
        # On the text with its printed lines joined (search_text), so a
        # phrase that wraps onto the next line is still found - but only for
        # a page that could hold it: one with the piece itself as stored, or,
        # if a line break splits it, with one of its halves intact (a break
        # falls in one half or the other). The rest never reach the
        # line-joining, which runs in Python for each page it's asked about.
        conditions, args = [], []
        for piece in thai_pieces:
            half = len(piece) // 2
            if half:
                conditions.append("(instr(documents.markdown, ?) > 0 OR ((instr(documents.markdown, ?) > 0"
                                  " OR instr(documents.markdown, ?) > 0)"
                                  " AND instr(search_text(documents.markdown), ?) > 0))")
                args += [piece, piece[:half], piece[half:], piece]
            else:
                conditions.append("instr(documents.markdown, ?) > 0")  # one letter: no line break inside
                args.append(piece)
        anywhere = " OR ".join(conditions)
        rows = conn.execute(
            f"""
            SELECT {_RESULT_COLUMNS}, documents.markdown
            FROM documents
            WHERE ({anywhere}) AND {_CURRENT_PAGE_ONLY}
            ORDER BY documents.source_filename, documents.page_number
            LIMIT ?
            """,
            (*args, limit + len(seen)),
        ).fetchall()
        for row in rows:
            if len(results) >= limit:
                break
            if row["id"] in seen:
                continue
            found = dict(row)
            markdown = found.pop("markdown")
            flowed = thai_search.flow(markdown)
            # Joining lines drops a hyphen that split a Thai word, so a piece
            # found as stored ("ธรรม-") may only be in the page as stored.
            if not any(piece in flowed for piece in thai_pieces):
                flowed = markdown
            found["snippet"] = _plain_snippet(flowed, thai_pieces)
            results.append(found)
    return results


# --- QnA (handwritten question slips, see backend/qna.py) ---
#
# Kept in their own tables rather than as rows in `documents`: a QnA page has
# a review status (pending/review/done/error) and four separately editable
# fields, not one markdown blob, and a slip that's still waiting for a human
# check shouldn't show up in Data Search as if it were finished text.

def create_qna_document(conn: sqlite3.Connection, source_filename: str, total_pages: int,
                        provider: str | None = None, model: str | None = None) -> int:
    """Creates the document plus one 'pending' row per page, so the page list
    is complete from the start and transcription can fill it in any order.
    `provider`/`model` read every page (see qna.transcribe_document)."""
    cur = conn.execute(
        "INSERT INTO qna_documents (source_filename, total_pages, created_at, provider, model) "
        "VALUES (?, ?, ?, ?, ?)",
        (source_filename, total_pages, datetime.now(timezone.utc).isoformat(), provider, model),
    )
    document_id = cur.lastrowid
    conn.executemany(
        "INSERT INTO qna_pages (document_id, page_number) VALUES (?, ?)",
        [(document_id, n) for n in range(1, total_pages + 1)],
    )
    conn.commit()
    return document_id


def list_qna_documents(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT d.id, d.source_filename, d.total_pages, d.created_at, d.provider, d.model,
               SUM(p.status = 'pending') AS pending, SUM(p.status = 'review') AS review,
               SUM(p.status = 'done') AS done, SUM(p.status = 'error') AS error
        FROM qna_documents d JOIN qna_pages p ON p.document_id = d.id
        GROUP BY d.id ORDER BY d.id DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def get_qna_document(conn: sqlite3.Connection, document_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM qna_documents WHERE id = ?", (document_id,)).fetchone()
    return dict(row) if row else None


def list_qna_pages(conn: sqlite3.Connection, document_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM qna_pages WHERE document_id = ? ORDER BY page_number", (document_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def get_qna_page(conn: sqlite3.Connection, page_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM qna_pages WHERE id = ?", (page_id,)).fetchone()
    return dict(row) if row else None


def qna_pages_to_transcribe(conn: sqlite3.Connection, document_id: int) -> list[int]:
    """Page numbers that have no transcription yet - never-run or failed
    pages. Pages already in review/done are never re-sent (that would cost
    money and could overwrite a human's corrections)."""
    rows = conn.execute(
        "SELECT page_number FROM qna_pages WHERE document_id = ? AND status IN ('pending', 'error') "
        "ORDER BY page_number", (document_id,)
    ).fetchall()
    return [r["page_number"] for r in rows]


# Statuses a transcription result may still land on. Anything else means a
# reviewer has saved the page since this transcription was requested (or it
# was deleted), and a late model response must not overwrite their work.
_QNA_TRANSCRIBABLE = "('pending', 'error')"


def save_qna_transcription(conn: sqlite3.Connection, document_id: int, page_number: int,
                           confidence: str, text: str, clean: str, fixes: str, notes: str,
                           ai_json: str, status: str = "review") -> bool:
    """Stores a model transcription - only if the page is still waiting for
    one. Returns False (and changes nothing) if it's already in review/done."""
    cur = conn.execute(
        f"""
        UPDATE qna_pages SET status = ?, confidence = ?, text = ?, clean = ?, fixes = ?,
                             notes = ?, ai_json = ?, error = NULL
        WHERE document_id = ? AND page_number = ? AND status IN {_QNA_TRANSCRIBABLE}
        """,
        (status, confidence, text, clean, fixes, notes, ai_json, document_id, page_number),
    )
    conn.commit()
    return cur.rowcount > 0


def set_qna_page_error(conn: sqlite3.Connection, document_id: int, page_number: int, error: str) -> bool:
    """Same guard as save_qna_transcription: never flips a reviewed page back to 'error'."""
    cur = conn.execute(
        f"UPDATE qna_pages SET status = 'error', error = ? "
        f"WHERE document_id = ? AND page_number = ? AND status IN {_QNA_TRANSCRIBABLE}",
        (error, document_id, page_number),
    )
    conn.commit()
    return cur.rowcount > 0


def update_qna_page(conn: sqlite3.Connection, page_id: int, text: str, clean: str, fixes: str,
                    notes: str, status: str, user_id: int | None = None) -> bool:
    """A reviewer's save (`user_id`: who). Returns False if page_id doesn't exist."""
    if status not in ("review", "done"):
        raise ValueError(f"status must be 'review' or 'done', not {status!r}")
    cur = conn.execute(
        """
        UPDATE qna_pages SET text = ?, clean = ?, fixes = ?, notes = ?, status = ?, reviewed_at = ?,
                             reviewed_by = ?
        WHERE id = ?
        """,
        (text, clean, fixes, notes, status, datetime.now(timezone.utc).isoformat(), user_id, page_id),
    )
    conn.commit()
    return cur.rowcount > 0


def delete_qna_document(conn: sqlite3.Connection, document_id: int) -> bool:
    conn.execute("DELETE FROM qna_pages WHERE document_id = ?", (document_id,))
    cur = conn.execute("DELETE FROM qna_documents WHERE id = ?", (document_id,))
    conn.commit()
    return cur.rowcount > 0
