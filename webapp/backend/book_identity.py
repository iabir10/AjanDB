"""
Picks the book name an uploaded file is stored under - see
db.claim_book_name() for why a name is claimed per file content rather
than taken straight from the upload.

Shared by /api/upload (main.py) and page-by-page review (review.py), the
two ingest paths that keep a copy of the uploaded file - that copy is how a
book stored before content hashes were recorded can still be recognised as
the same file when it's uploaded again.
"""
from . import db, originals, sources


def stored_file_sha256(source_filename: str, total_pages: int) -> str | None:
    """SHA-256 of the file this app holds for a book - its retained original,
    or else its resumable review source - or None if it holds neither."""
    path = originals.load(source_filename, total_pages)
    if path is None:
        loaded = sources.load(source_filename, total_pages)
        path = loaded[0] if loaded else None
    return db.file_sha256(path) if path else None


def claim(source_filename: str, total_pages: int, file_path: str) -> str:
    """Returns the name `file_path` (uploaded as `source_filename`) should be
    stored under: `source_filename` itself, unless a different file already
    holds that name and page count - then "name (2).ext", "name (3).ext", ..."""
    conn = db.get_connection()
    try:
        return db.claim_book_name(
            conn, source_filename, total_pages, db.file_sha256(file_path),
            legacy_sha256=lambda name: stored_file_sha256(name, total_pages))
    finally:
        conn.close()
