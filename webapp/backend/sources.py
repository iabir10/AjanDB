"""
Durable storage for the *original* uploaded PDF of a page-by-page review
session, so an incomplete book (cancelled partway through review, or just
abandoned - browser closed, server restarted) can be resumed later instead
of starting over from page 1 - see review.py's start()/resume()/cancel().

This is new: every other part of this app deliberately discards the
source file once conversion finishes (the whole design keeps only the
resulting markdown/images, not the original upload - see the README's
"Where is the output .md saved?" note). A review session now keeps a copy
specifically because it can end - cancelled or simply abandoned - long
before conversion is done, and the only way to continue from where it
left off is to still have the file. The API key used for that session is
never part of what's saved here (same "never persisted server-side" rule
every other browser-supplied key in this app follows) - resuming a
vision-engine session that has no key in the backend's own environment
will need one supplied again at that point.

Bulk /api/upload never goes through this: it converts a whole file in one
shot and only saves anything to the database if that whole conversion
succeeds, so there's never a partial result to resume - either the upload
worked, or nothing was saved and re-uploading is the only option anyway.

Keyed by (source_filename, total_pages) - the same "book identity" used
throughout backend/db.py - since a review session doesn't have a database
row of its own until at least one page is approved. The settings also
record that identity (and when they were last written), so Data Store can
list unfinished reviews by name (see list_resumable), and "Finish later"
keeps the page left on screen as a `draft` (see save_draft).
"""
import glob
import hashlib
import json
import os
import shutil
from datetime import datetime, timezone

SOURCES_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "sources"
)


def _book_key(source_filename: str, total_pages: int) -> str:
    digest = hashlib.sha256(f"{source_filename}::{total_pages}".encode("utf-8")).hexdigest()
    return digest[:24]


def _paths(source_filename: str, total_pages: int) -> tuple[str, str]:
    key = _book_key(source_filename, total_pages)
    return (
        os.path.join(SOURCES_DIR, f"{key}.pdf"),
        os.path.join(SOURCES_DIR, f"{key}.json"),
    )


def _write(json_path: str, source_filename: str, total_pages: int, settings: dict) -> None:
    record = {**settings, "source_filename": source_filename, "total_pages": total_pages,
              "updated_at": datetime.now(timezone.utc).isoformat()}
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(record, f)


def save(pdf_path: str, source_filename: str, total_pages: int, settings: dict) -> None:
    """Copies `pdf_path` into durable storage and records `settings`
    (engine/provider/model/langs/category/auto_validate/next_index) as its
    resume point - called once from review.start(). `pdf_path` itself is
    untouched (review.py owns and eventually deletes its own copy)."""
    os.makedirs(SOURCES_DIR, exist_ok=True)
    pdf_dest, json_dest = _paths(source_filename, total_pages)
    shutil.copy(pdf_path, pdf_dest)
    _write(json_dest, source_filename, total_pages, settings)


def update(source_filename: str, total_pages: int, settings: dict) -> None:
    """Overwrites the settings recorded for this book - called after every
    approve()/skip() (see review._advance()) with the session's *current*
    full settings (not just next_index), so a category that only gets
    decided partway through (auto-suggested on the first approval, not
    known yet at start()) is still there if this session is cancelled or
    abandoned and later resumed - a partial update that touched only
    next_index would leave a resumed session re-guessing a category that
    might not match the pages already saved under it. A no-op if nothing
    was ever saved for this book (e.g. it was already cleaned up by
    _advance()'s "done" branch). Drops any draft: it was the page before
    the one now waiting."""
    _, json_path = _paths(source_filename, total_pages)
    if not os.path.exists(json_path):
        return
    _write(json_path, source_filename, total_pages, settings)


def save_draft(source_filename: str, total_pages: int, draft: dict) -> bool:
    """Keeps the page left on screen by "Finish later" - its index, the
    reviewer's text and tick, and the rest of the converted page - so
    resuming shows it again instead of reading it anew. False if this book
    has nothing resumable to attach it to."""
    _, json_path = _paths(source_filename, total_pages)
    if not os.path.exists(json_path):
        return False
    with open(json_path, "r", encoding="utf-8") as f:
        settings = json.load(f)
    _write(json_path, source_filename, total_pages, {**settings, "draft": draft})
    return True


def list_resumable(known_books: list[tuple[str, int]] = ()) -> list[dict]:
    """Every review that can be carried on, most recently touched first:
    {source_filename, total_pages, next_page, engine, provider, model,
    has_draft, updated_at, user_id}. Settings written before they recorded their
    book are matched against `known_books` ((source_filename, total_pages)
    pairs in the library); one that matches nothing can't be named, so it's
    left out."""
    by_key = {_book_key(name, pages): (name, pages) for name, pages in known_books}
    found = []
    for json_path in glob.glob(os.path.join(SOURCES_DIR, "*.json")):
        key = os.path.splitext(os.path.basename(json_path))[0]
        if not os.path.exists(os.path.join(SOURCES_DIR, f"{key}.pdf")):
            continue
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                settings = json.load(f)
        except (OSError, ValueError):
            continue
        name, pages = settings.get("source_filename"), settings.get("total_pages")
        if not name or not pages:
            if key not in by_key:
                continue
            name, pages = by_key[key]
        updated_at = settings.get("updated_at") or datetime.fromtimestamp(
            os.path.getmtime(json_path), timezone.utc).isoformat()
        found.append({
            "source_filename": name, "total_pages": pages,
            "next_page": settings.get("next_index", 0) + 1,
            "engine": settings.get("engine"), "provider": settings.get("provider"),
            "model": settings.get("model"),
            "has_draft": bool(settings.get("draft")), "updated_at": updated_at,
            "user_id": settings.get("user_id"),  # who worked on it last (accounts), or None
        })
    return sorted(found, key=lambda e: e["updated_at"], reverse=True)


def load(source_filename: str, total_pages: int) -> tuple[str, dict] | None:
    """Returns (pdf_path, settings) if this book has a resumable source
    saved, or None. `pdf_path` points at the durable copy - callers must
    make their own throwaway copy before handing it to anything that takes
    ownership of (and deletes) its input, like review.py's session
    machinery."""
    pdf_path, json_path = _paths(source_filename, total_pages)
    if not (os.path.exists(pdf_path) and os.path.exists(json_path)):
        return None
    with open(json_path, "r", encoding="utf-8") as f:
        settings = json.load(f)
    return pdf_path, settings


def exists(source_filename: str, total_pages: int) -> bool:
    pdf_path, json_path = _paths(source_filename, total_pages)
    return os.path.exists(pdf_path) and os.path.exists(json_path)


def delete(source_filename: str, total_pages: int) -> None:
    """Called once a review session reaches its last page naturally (see
    review._advance()'s "done" branch) - every page has been approved or
    deliberately skipped by then, so there's nothing left to resume and no
    reason to keep the original file around. Never called from cancel():
    that's exactly the case resuming exists for."""
    pdf_path, json_path = _paths(source_filename, total_pages)
    for path in (pdf_path, json_path):
        if os.path.exists(path):
            os.unlink(path)
