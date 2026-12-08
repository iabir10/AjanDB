"""
FastAPI backend for AjanDB: upload unstructured files -> markdown in SQLite,
keyword search over stored files, and a chatbot endpoint that compiles a
book from whatever matches a topic.

Run with:
    uvicorn backend.main:app --reload --app-dir webapp
"""
import asyncio
import base64
import hashlib
import hmac
import html
import mimetypes
import os
import re
import secrets
import shutil
import tempfile
import threading
import uuid
from urllib.parse import quote

import requests
from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import (book_compiler, book_docx, book_identity, categorize, content_studio, convert, db, models,
               originals, qna, review, second_review, sources, spellcheck, tts)

app = FastAPI(title="AjanDB")


# --- Tester password ---
# When AJANDB_PASSWORD is set (deploy.sh sets one whenever it opens a public
# tunnel; a server sets it in webapp/.env), every request - pages, API,
# images - needs it. This app has no user accounts, and a shared link would
# otherwise expose the whole library, deleting included, plus whatever API
# key the server holds.
#
# A browser gets the app's own sign-in page, and the password, once right,
# is remembered as a cookie. It used to be the browser's built-in HTTP Basic
# pop-up, which some browsers - and the in-app browsers of chat apps, where
# testers tap the link - never show: the tester saw a blank page and no way
# in. HTTP Basic credentials still work, for scripts and curl.
_AUTH_COOKIE = "ajandb_auth"
_AUTH_COOKIE_MAX_AGE = 30 * 24 * 3600  # a month, then the sign-in page again
_OPEN_PATHS = ("/login",)


def _tester_password() -> str | None:
    """Read per request, not at import, so tests can set it with monkeypatch."""
    return os.environ.get("AJANDB_PASSWORD") or None


def _auth_token(password: str) -> str:
    """The sign-in cookie's value. Derived from the password, so the password
    itself never sits in the browser, and changing it signs everyone out."""
    return hmac.new(password.encode(), b"AjanDB tester sign-in", hashlib.sha256).hexdigest()


def _signed_in(request: Request, password: str) -> bool:
    cookie = request.cookies.get(_AUTH_COOKIE, "")
    if cookie and secrets.compare_digest(cookie.encode(), _auth_token(password).encode()):
        return True
    supplied = ""
    header = request.headers.get("authorization", "")
    if header.lower().startswith("basic "):
        try:
            supplied = base64.b64decode(header[6:]).decode("utf-8").partition(":")[2]
        except (ValueError, UnicodeDecodeError):
            pass  # malformed header - treated as no password
    return secrets.compare_digest(supplied.encode(), password.encode())


def _safe_next(target) -> str:
    """Where to go after signing in: a path on this site, never another site."""
    target = str(target or "")
    return target if target.startswith("/") and not target.startswith(("//", "/\\")) else "/"


_SIGN_IN_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in - AjanDB</title>
<style>
  :root { color-scheme: light dark; --bg: #f3f5f7; --panel: #fff; --fg: #1b222c; --muted: #586170;
    --border: #c7cdd5; --accent: #2f5d50; --accent-hover: #244a40; --accent-fg: #fff;
    --ring: rgba(47, 93, 80, .28); --danger: #b3261e; --danger-bg: #fdecea; }
  @media (prefers-color-scheme: dark) { :root { --bg: #101419; --panel: #181e26; --fg: #e5e9ef;
    --muted: #a2abb8; --border: #3a4350; --accent: #7fb8a4; --accent-hover: #95c8b6;
    --accent-fg: #0d1a15; --ring: rgba(127, 184, 164, .32); --danger: #f2998f; --danger-bg: #3a1e1c; } }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 1rem;
    background: var(--bg); color: var(--fg);
    font: 15px/1.5 "Segoe UI", "Leelawadee UI", "Noto Sans Thai", "Noto Sans", system-ui, sans-serif; }
  form { width: min(100%, 23rem); padding: 1.75rem 1.6rem 1.6rem; background: var(--panel);
    border: 1px solid var(--border); border-radius: 12px; box-shadow: 0 16px 40px rgba(16, 24, 40, .12); }
  .brand { display: flex; align-items: center; gap: .6rem; font-size: 1.1rem; font-weight: 700; }
  .brand svg { width: 30px; height: 30px; }
  .brand rect { fill: var(--accent); }
  .brand path { fill: none; stroke: var(--accent-fg); stroke-width: 1.7; stroke-linejoin: round; }
  h1 { margin: 1.25rem 0 .25rem; font-size: 1.35rem; }
  p { margin: 0 0 1.1rem; color: var(--muted); font-size: .92rem; }
  .error { margin: 0 0 1rem; padding: .55rem .75rem; border-radius: 8px; background: var(--danger-bg);
    color: var(--danger); font-weight: 600; }
  label { display: block; margin-bottom: .35rem; font-size: .88rem; font-weight: 600; color: var(--muted); }
  input[type=password] { width: 100%; min-height: 2.6rem; padding: .5rem .75rem; border: 1px solid var(--border);
    border-radius: 8px; background: var(--panel); color: var(--fg); font: inherit; }
  input[type=password]:focus { outline: none; border-color: var(--accent); box-shadow: 0 0 0 3px var(--ring); }
  button { width: 100%; min-height: 2.6rem; margin-top: 1rem; border: 0; border-radius: 8px;
    background: var(--accent); color: var(--accent-fg); font: inherit; font-weight: 650; cursor: pointer; }
  button:hover { background: var(--accent-hover); }
  button:focus-visible { outline: none; box-shadow: 0 0 0 3px var(--ring); }
</style>
</head>
<body>
<form method="post" action="/login">
  <div class="brand">
    <svg viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="8"/><path d="M8 10.6c2.7-1.3 5.3-1.3 8 0v11.8c-2.7-1.3-5.3-1.3-8 0zM24 10.6c-2.7-1.3-5.3-1.3-8 0v11.8c2.7-1.3 5.3-1.3 8 0z"/></svg>
    <span>AjanDB</span>
  </div>
  <h1>Sign in</h1>
  <p>Type the tester password you were given.</p>
  {error}
  <label for="password">Password</label>
  <input id="password" name="password" type="password" autocomplete="current-password" required autofocus>
  <input type="hidden" name="next" value="{next}">
  <button type="submit">Sign in</button>
</form>
</body>
</html>
"""


def _sign_in_page(next_path: str = "/", error: str = "", status_code: int = 401) -> HTMLResponse:
    # {error} first: `next` comes from the request, and a "{error}" inside it
    # must stay text, not become markup inside the value="" attribute.
    body = _SIGN_IN_PAGE.replace(
        "{error}", f'<p class="error" role="alert">{html.escape(error)}</p>' if error else "").replace(
        "{next}", html.escape(_safe_next(next_path)))
    return HTMLResponse(body, status_code=status_code)


@app.middleware("http")
async def require_tester_password(request: Request, call_next):
    """See "Tester password" above. Deliberately no WWW-Authenticate header on
    the 401s: it's what makes a browser pop up its own sign-in box, the one
    that didn't show in some browsers - and would also pop up mid-session
    over the app if an API call were turned away."""
    password = _tester_password()
    if not password or request.url.path in _OPEN_PATHS or _signed_in(request, password):
        return await call_next(request)
    if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
        # A page being opened: show the sign-in form, which comes back here.
        target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return _sign_in_page(target)
    return JSONResponse({"detail": "Not signed in - reload the page and sign in."}, status_code=401)


@app.get("/login")
def sign_in_form(next: str = "/"):
    if not _tester_password():
        return RedirectResponse(_safe_next(next), status_code=303)  # nothing to sign in to
    return _sign_in_page(next, status_code=200)


@app.post("/login")
async def sign_in(request: Request):
    form = await request.form()
    target = _safe_next(form.get("next"))
    password = _tester_password()
    if not password:
        return RedirectResponse(target, status_code=303)
    supplied = str(form.get("password") or "")
    if not secrets.compare_digest(supplied.encode(), password.encode()):
        await asyncio.sleep(0.5)  # makes guessing slower, without holding up anyone else
        return _sign_in_page(target, error="That password isn't right - try again.")
    response = RedirectResponse(target, status_code=303)
    # Secure when the browser came in over HTTPS (Caddy or a tunnel in front
    # of this server says so); plain http only for a local test.
    https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(_AUTH_COOKIE, _auth_token(password), max_age=_AUTH_COOKIE_MAX_AGE,
                        httponly=True, samesite="lax", secure=https, path="/")
    return response


# A second line of defence behind the frontend's escaping (see
# frontend/render.js): even if stored document text did reach the page as
# markup, a policy without 'unsafe-inline' scripts blocks inline <script>
# and on*= event-handler attributes from running. Inline *styles* stay
# allowed - app.js positions line numbers with style="" attributes. The
# frontend loads nothing from other origins, so 'self' covers everything.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
)
# FastAPI's interactive API docs load Swagger/ReDoc from a CDN.
_CSP_EXEMPT_PATHS = ("/docs", "/docs/oauth2-redirect", "/redoc")


# The frontend is plain static files with no build step or versioned names,
# so a browser that cached last week's app.js keeps running it against
# today's backend (seen as an empty Model dropdown right after an update).
# no-cache doesn't stop caching - it makes the browser revalidate against
# the ETag on every load, which is a tiny 304 when nothing changed.
_REVALIDATE_CONTENT_TYPES = ("text/html", "text/css", "application/javascript", "text/javascript")


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    content_type = response.headers.get("content-type", "")
    if content_type.startswith("text/html") and request.url.path not in _CSP_EXEMPT_PATHS:
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    if content_type.startswith(_REVALIDATE_CONTENT_TYPES) and not request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


_FRONTEND_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend"
)


@app.get("/images/{filename}")
def get_image(filename: str):
    """Serves an extracted image (see convert.py's _save_image_as_jpg) -
    a plain route reading convert.IMAGES_DIR fresh on every request rather
    than a StaticFiles mount, which would otherwise bake in whatever
    directory existed at import time and not follow along if that ever
    changes (as it does in tests, via monkeypatch). filename is reduced to
    its basename first so a malformed value can't escape IMAGES_DIR."""
    path = os.path.join(convert.IMAGES_DIR, os.path.basename(filename))
    if not os.path.isfile(path):
        raise HTTPException(404, "Image not found")
    return FileResponse(path, media_type="image/jpeg")


@app.get("/audio/{filename}")
def get_audio(filename: str):
    """Serves generated speech audio (see tts.py) - same pattern as
    get_image above: a plain route reading tts.AUDIO_DIR fresh on every
    request, not a StaticFiles mount, so tests can monkeypatch it."""
    path = os.path.join(tts.AUDIO_DIR, os.path.basename(filename))
    if not os.path.isfile(path):
        raise HTTPException(404, "Audio not found")
    return FileResponse(path, media_type="audio/mpeg")


@app.get("/generated-images/{filename}")
def get_generated_image(filename: str):
    """Serves an image generated by content_studio.py - same pattern as
    get_image/get_audio above."""
    path = os.path.join(content_studio.IMAGES_DIR, os.path.basename(filename))
    if not os.path.isfile(path):
        raise HTTPException(404, "Image not found")
    return FileResponse(path, media_type="image/png")


@app.get("/generated-videos/{filename}")
def get_generated_video(filename: str):
    """Serves a video assembled by content_studio.py - same pattern as
    get_image/get_audio above."""
    path = os.path.join(content_studio.VIDEOS_DIR, os.path.basename(filename))
    if not os.path.isfile(path):
        raise HTTPException(404, "Video not found")
    return FileResponse(path, media_type="video/mp4")


class InvalidClientKey(ValueError):
    """A browser-supplied API key that can't be a real key for its provider.
    A ValueError, so background jobs already report it as a 400 job error;
    request handlers get the same 400 via the exception handler below."""


@app.exception_handler(InvalidClientKey)
async def _invalid_client_key_response(request: Request, exc: InvalidClientKey):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


_KEY_RULES = {
    # provider: (display name, required prefix, the *other* provider's name/prefix)
    "anthropic": ("Anthropic", "sk-ant-", ("OpenAI", "sk-")),
    "openai": ("OpenAI", "sk-", ("Anthropic", "sk-ant-")),
}


def _check_client_key(provider: str, key: str | None) -> str | None:
    """Returns `key` with surrounding whitespace removed (None if blank), or
    raises InvalidClientKey when it plainly isn't a key for `provider` - e.g.
    terminal output pasted into the field, or the other provider's key.
    Catching that here gives a message that says what's wrong, instead of the
    provider's bare "401 Incorrect API key provided". This is a format check
    only: a well-formed key can still be revoked or lack billing."""
    if key is None or not key.strip():
        return None
    key = key.strip()
    where = f"The {models.PROVIDER_NAME[provider]} key in the API Keys panel"
    fix = "Clear the field and paste the key again from your provider's API keys page."
    if any(c.isspace() or ord(c) < 32 for c in key):
        raise InvalidClientKey(
            f"{where} contains spaces or line breaks, so other text was probably pasted along "
            f"with it. {fix}")
    if provider == "xai":
        # xAI's docs give no key format, so only another provider's key is
        # caught - "sk-ant-" checked before the shorter "sk-".
        for owner in ("anthropic", "openai"):
            owner_name, owner_prefix, _ = _KEY_RULES[owner]
            if key.startswith(owner_prefix):
                raise InvalidClientKey(f"{where} looks like an {owner_name} key (it starts with "
                                       f"'{owner_prefix}'). Paste it into the {owner_name} field instead.")
        return key
    name, prefix, (other_name, other_prefix) = _KEY_RULES[provider]
    if provider == "openai" and key.startswith(other_prefix):
        raise InvalidClientKey(f"{where} looks like an {other_name} key (it starts with "
                               f"'{other_prefix}'). Paste it into the {other_name} field instead.")
    if not key.startswith(prefix):
        if provider == "anthropic" and key.startswith(other_prefix):
            raise InvalidClientKey(f"{where} looks like an {other_name} key. Paste it into the "
                                   f"{other_name} field instead.")
        raise InvalidClientKey(
            f"{where} doesn't look like an {name} key - those start with '{prefix}', but this "
            f"starts with '{key[:8]}'. {fix}")
    return key


@app.get("/api/models")
def list_models():
    """The providers and models the Data Store tab's picker offers, plus
    each provider's default - see backend/models.py - and the conversion
    engines this server offers (see offered_engines)."""
    return {**models.catalog(), "engines": offered_engines()}


_ENGINES = ("classical", "vision")
_ENGINE_NAMES = {"classical": "Classical OCR", "vision": "vision model"}


def offered_engines() -> list[str]:
    """The conversion engines this server offers, the default first:
    AJANDB_ENGINES as a comma list - "vision" for a deployment that reads
    every scan with a vision model, so nobody converts a book with the
    weaker local OCR by mistake. Unset or unrecognised: both, Classical OCR
    first. Read per call, like AJANDB_PASSWORD, so tests can set it."""
    wanted = [e.strip().lower() for e in os.environ.get("AJANDB_ENGINES", "").split(",")]
    engines = [e for e in dict.fromkeys(wanted) if e in _ENGINES]
    return engines or list(_ENGINES)


def _resolve_engine(engine: str | None) -> str:
    """The engine asked for, or this server's default when none was. One
    this server has switched off is refused (400); an unknown name is left
    to the existing checks."""
    offered = offered_engines()
    engine = (engine or "").strip().lower() or offered[0]
    if engine in _ENGINES and engine not in offered:
        name = _ENGINE_NAMES[engine]
        raise HTTPException(400, f"{name[0].upper()}{name[1:]} is switched off on this server - "
                                 f"use the {_ENGINE_NAMES[offered[0]]} instead.")
    return engine


# The async routes below (uploads, review start) hand their slow parts -
# copying a big scan, converting a page - to a worker thread with
# run_in_threadpool. Run on the event loop itself, they froze every other
# request for as long as they took: one tester starting a review held up
# everyone else's pages and polls for the whole vision-model call.
def _save_upload(file: UploadFile, suffix: str) -> str:
    """Copies an upload to a temp file of its own and returns the path."""
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        shutil.copyfileobj(file.file, tmp)
        return tmp.name


def _resolve_client_key(provider: str | None, anthropic_key: str | None,
                         openai_key: str | None, xai_key: str | None = None) -> str | None:
    """Picks whichever browser-supplied key matches `provider` (defaulting
    to "anthropic", same default every provider-aware module here uses).
    Returns None when the matching key wasn't supplied - callers then fall
    back to the backend's own environment variables, unchanged. Raises
    InvalidClientKey if the matching key is malformed (see _check_client_key);
    the other providers' keys aren't checked, since they won't be used."""
    resolved_provider = (provider or "anthropic").lower()
    if resolved_provider == "openai":
        return _check_client_key("openai", openai_key)
    if resolved_provider == "xai":
        return _check_client_key("xai", xai_key)
    return _check_client_key("anthropic", anthropic_key)


# --- Upload jobs ---
#
# OCR (classical or vision-LLM) can take anywhere from milliseconds to many
# minutes per document, and this app is typically reached through a tunnel
# (cloudflared, ngrok, ...) or a flaky mobile connection - neither promises
# a single HTTP request stays alive that long. A request that does get cut
# mid-flight shows up client-side as "<!DOCTYPE ...> is not valid JSON" (the
# tunnel/proxy's own error page instead of our JSON), which is exactly what
# happened here: real conversion work was still running when the connection
# was cancelled after several minutes.
#
# So /api/upload does no OCR itself: it saves the file, hands the actual
# work to a background thread, and returns a job id immediately. The
# frontend polls /api/upload/{job_id} - each poll is a fast, cheap request,
# so nothing depends on one connection surviving the whole conversion.
# In-memory (not persisted) is fine here: single-process app, jobs are
# short-lived, and a restart mid-job would have lost that upload anyway.
_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()

# Log lines per job, kept separate from `_jobs` (which _set_job overwrites
# wholesale on every status change) so the running "converting / saved"
# history survives from "processing" through to "done"/"error" - the
# frontend polls this alongside status to render a live console instead of
# just a single current-status line.
_job_logs: dict[str, list[str]] = {}


def _set_job(job_id: str, **fields):
    with _jobs_lock:
        _jobs[job_id] = fields


def _upload_log(job_id: str, message: str):
    print(f"[upload {job_id[:8]}] {message}", flush=True)
    with _jobs_lock:
        _job_logs.setdefault(job_id, []).append(message)


def _run_upload_job(job_id: str, tmp_path: str, filename: str, ext: str,
                     engine: str, provider: str | None, model: str | None,
                     category: str | None, anthropic_api_key: str | None,
                     openai_api_key: str | None, dpi: int, xai_api_key: str | None = None):
    try:
        _run_upload_job_steps(job_id, tmp_path, filename, ext, engine, provider, model, category,
                              anthropic_api_key, openai_api_key, dpi, xai_api_key)
    except Exception as e:
        # Anything after conversion - claiming a name, saving the original,
        # the database insert - must still end the job, or the browser polls
        # a "processing" job forever.
        _upload_log(job_id, f"ERROR: Failed to save {filename}: {e}")
        _set_job(job_id, status="error", code=500, detail=f"Failed to save {filename}: {e}")
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


def _run_upload_job_steps(job_id: str, tmp_path: str, filename: str, ext: str,
                          engine: str, provider: str | None, model: str | None,
                          category: str | None, anthropic_api_key: str | None,
                          openai_api_key: str | None, dpi: int, xai_api_key: str | None = None):
    _upload_log(job_id, f"Starting: {filename} (engine={engine}, provider={provider or 'default'})")

    def _progress(page_number: int, total_pages: int):
        _upload_log(job_id, f"Converting page {page_number + 1}/{total_pages}...")

    try:
        vision_key = _resolve_client_key(provider, anthropic_api_key, openai_api_key, xai_api_key)
        chunks = convert.convert_to_markdown(
            tmp_path, filename, engine=engine, provider=provider, model=model,
            api_key=vision_key, dpi=dpi, progress=_progress)
    except ValueError as e:
        _upload_log(job_id, f"ERROR: {e}")
        _set_job(job_id, status="error", code=400, detail=str(e))
        return
    except RuntimeError as e:
        _upload_log(job_id, f"ERROR: {e}")
        _set_job(job_id, status="error", code=503, detail=str(e))
        return
    except Exception as e:
        _upload_log(job_id, f"ERROR: Failed to convert {filename}: {e}")
        _set_job(job_id, status="error", code=422, detail=f"Failed to convert {filename}: {e}")
        return

    book_name = book_identity.claim(filename, len(chunks), tmp_path)
    if book_name != filename:
        _upload_log(job_id, f"A different file named {filename} with the same page count is already "
                            f"in the library - saving this one as {book_name}")
    originals.save(tmp_path, book_name, len(chunks))
    filename = book_name

    _upload_log(job_id, f"Converted {filename}: {len(chunks)} chunk(s)")

    resolved_category = (category or "").strip()
    if not resolved_category:
        sample_text = "\n\n".join(c["markdown"] for c in chunks[:2])
        if anthropic_api_key:
            resolved_category = categorize.suggest_category(
                sample_text, provider="anthropic", api_key=anthropic_api_key) or "Uncategorized"
        elif openai_api_key:
            resolved_category = categorize.suggest_category(
                sample_text, provider="openai", api_key=openai_api_key) or "Uncategorized"
        elif xai_api_key:
            resolved_category = categorize.suggest_category(
                sample_text, provider="xai", api_key=xai_api_key) or "Uncategorized"
        else:
            resolved_category = categorize.suggest_category(
                sample_text, provider=provider, model=model) or "Uncategorized"

    source_type = ext.lstrip(".")
    conn = db.get_connection()  # own connection - sqlite3 connections aren't shared across threads
    try:
        chunk_ids = db.insert_chunks(conn, filename, source_type, resolved_category, chunks)
    finally:
        conn.close()

    _upload_log(job_id, f"Done: saved {len(chunk_ids)} chunk(s), category '{resolved_category}'")
    _set_job(
        job_id, status="done",
        result={
            "source_filename": filename,
            "source_type": source_type,
            "category": resolved_category,
            "chunks": [{"id": cid, **chunk} for cid, chunk in zip(chunk_ids, chunks)],
        },
    )


@app.post("/api/upload")
async def upload(
    file: UploadFile = File(...),
    engine: str | None = Form(None),  # None: this server's default (see offered_engines)
    provider: str | None = Form(None),
    model: str | None = Form(None),
    category: str | None = Form(None),
    anthropic_api_key: str | None = Form(None),
    openai_api_key: str | None = Form(None),
    xai_api_key: str | None = Form(None),
    dpi: int = Form(convert.VISION_DPI_DEFAULT),
):
    """`engine`="vision" routes scanned PDF pages through a per-page LLM call
    (`provider`: "anthropic", "openai" or "xai") instead of local Tesseract -
    see convert.pdf_to_markdown_vision. Needs the matching API key, either
    typed into the frontend (sent here as `anthropic_api_key`/`openai_api_key`/
    `xai_api_key` - stored only in the browser, never persisted server-side)
    or set as ANTHROPIC_API_KEY/OPENAI_API_KEY/XAI_API_KEY in the backend's
    environment; none is the same as a claude.ai/ChatGPT/Grok subscription.

    `dpi` only matters for the vision engine - the resolution of the page
    image actually sent to the model (see convert.pdf_to_markdown_vision);
    denser/smaller handwriting can benefit from a value higher than the
    default. Validated (and, if out of range, rejected) inside
    convert.convert_to_markdown, same as an unknown `engine` already is -
    surfaces as a job error, not a request-time 400, since this runs in the
    background.

    `category` is optional - leave it blank to have it auto-suggested from
    the converted content using whichever key is available (falls back to
    "Uncategorized" if none is; that's never a hard failure).

    Returns immediately with a job id - the actual conversion (which can
    take a long time for scanned PDFs) runs in the background. Poll
    GET /api/upload/{job_id} for the result."""
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in convert.SUPPORTED_EXTENSIONS:
        raise HTTPException(400, f"Unsupported file type: {ext or '(none)'}")
    engine = _resolve_engine(engine)
    model = models.normalize_model(model)
    if engine == "vision":
        # Malformed key -> 400 now, rather than a job that fails a moment later.
        _resolve_client_key(provider, anthropic_api_key, openai_api_key, xai_api_key)

    tmp_path = await run_in_threadpool(_save_upload, file, ext)

    job_id = uuid.uuid4().hex
    _set_job(job_id, status="processing")
    threading.Thread(
        target=_run_upload_job,
        args=(job_id, tmp_path, file.filename, ext, engine, provider, model,
              category, anthropic_api_key, openai_api_key, dpi, xai_api_key),
        daemon=True,
    ).start()

    return {"job_id": job_id, "status": "processing"}


def _job_status_response(job_id: str, not_found_detail: str) -> dict:
    """Shared polling response shape for every background-job endpoint
    (uploads, and content-generation below) - each job is just a job_id
    key into the same `_jobs`/`_job_logs` dicts regardless of what kind of
    work it's tracking."""
    with _jobs_lock:
        job = _jobs.get(job_id)
        log = list(_job_logs.get(job_id, []))
    if not job:
        raise HTTPException(404, not_found_detail)
    if job["status"] == "processing":
        return {"status": "processing", "log": log}
    if job["status"] == "error":
        raise HTTPException(job["code"], job["detail"])
    return {"status": "done", "log": log, **job["result"]}


@app.get("/api/upload/{job_id}")
def upload_status(job_id: str):
    return _job_status_response(job_id, "Unknown upload job")


class ReviewApproveRequest(BaseModel):
    markdown: str | None = None  # a human edit to save instead of the converted text, if given
    needs_review: bool | None = None  # override the auto-computed flag, if given


@app.post("/api/review/start")
async def review_start(
    file: UploadFile = File(...),
    engine: str | None = Form(None),  # None: this server's default (see offered_engines)
    provider: str | None = Form(None),
    model: str | None = Form(None),
    langs: str | None = Form(None),
    category: str | None = Form(None),
    anthropic_api_key: str | None = Form(None),
    openai_api_key: str | None = Form(None),
    xai_api_key: str | None = Form(None),
    auto_validate: bool = Form(False),
    ensemble_verify: bool = Form(False),
    dpi: int = Form(convert.VISION_DPI_DEFAULT),
):
    """Starts a page-by-page review session: converts and returns page 1
    immediately, alongside a rendered preview image, so the frontend can
    show scan-vs-markdown side by side and let a human approve (optionally
    after editing) or skip each page before it's saved - see
    backend/review.py for the full flow. PDF only; other file types have no
    OCR step for a human to check page-by-page.

    `dpi` only matters for the vision engine - see convert.pdf_to_markdown_vision
    and convert.VISION_DPI_MIN/MAX for the valid range and what it trades
    off; an out-of-range value raises the same ValueError->400 path as an
    unknown `engine`."""
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext != ".pdf":
        raise HTTPException(400, "Page-by-page review is only supported for PDFs")
    engine = _resolve_engine(engine)
    if engine not in _ENGINES:
        raise HTTPException(400, f"Unknown conversion engine {engine!r} - expected 'classical' or 'vision'")

    model = models.normalize_model(model)
    api_key = _resolve_client_key(provider, anthropic_api_key, openai_api_key, xai_api_key)

    tmp_path = await run_in_threadpool(_save_upload, file, ext)

    try:
        # Page 1 is converted right here - up to a minute with a vision
        # model - so in a worker thread, not on the event loop.
        return await run_in_threadpool(
            review.start, tmp_path, file.filename, engine=engine, provider=provider, model=model,
            langs=langs, category=category, api_key=api_key, auto_validate=auto_validate,
            ensemble_verify=ensemble_verify, dpi=dpi)
    except ValueError as e:
        os.unlink(tmp_path)
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        os.unlink(tmp_path)
        raise HTTPException(503, str(e))
    except Exception as e:
        os.unlink(tmp_path)
        raise HTTPException(422, f"Failed to convert page 1 of {file.filename}: {e}")


@app.post("/api/review/{session_id}/approve")
def review_approve(session_id: str, req: ReviewApproveRequest):
    try:
        return review.approve(session_id, markdown=req.markdown, needs_review=req.needs_review)
    except KeyError:
        raise HTTPException(404, "Unknown review session")
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(422, f"Failed to convert the next page: {e}")


@app.get("/api/review/{session_id}/saved-page")
def review_saved_page(session_id: str, before: int):
    """An earlier page of this review that's already saved - the last one
    before page `before` - with its scan, to look at or correct (see
    review.saved_page). The page waiting for approval stays waiting."""
    try:
        return review.saved_page(session_id, before)
    except KeyError:
        raise HTTPException(404, "Unknown review session")
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.post("/api/review/{session_id}/skip")
def review_skip(session_id: str):
    try:
        return review.skip(session_id)
    except KeyError:
        raise HTTPException(404, "Unknown review session")
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(422, f"Failed to convert the next page: {e}")


@app.post("/api/review/{session_id}/retry")
def review_retry(session_id: str):
    """Re-attempts converting the page after the last approve()/skip() call -
    use this if that request failed (e.g. a transient vision-LLM API error)
    instead of resubmitting approve()/skip(), which would reject the retry
    as there being nothing currently pending."""
    try:
        return review.retry(session_id)
    except KeyError:
        raise HTTPException(404, "Unknown review session")
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(422, f"Failed to convert the next page: {e}")


class VerifyRequest(BaseModel):
    provider: str | None = None  # which vision-LLM to cross-check against - "anthropic" (default), "openai" or "xai"
    model: str | None = None
    anthropic_api_key: str | None = None  # typed into the frontend - stored only in the browser
    openai_api_key: str | None = None
    xai_api_key: str | None = None


@app.post("/api/review/{session_id}/verify")
def review_verify(session_id: str, req: VerifyRequest):
    """Cross-checks the page currently awaiting review against a second
    vision-LLM call, independent of whatever engine/provider produced the
    pending transcription, and returns a word-level diff plus an agreement
    percentage - see review.verify_second_opinion for why this is a more
    trustworthy signal than either model's own confidence score. Doesn't
    touch approve/skip/save state; safe to call more than once."""
    api_key = _resolve_client_key(req.provider, req.anthropic_api_key, req.openai_api_key, req.xai_api_key)
    try:
        return review.verify_second_opinion(
            session_id, provider=req.provider, model=models.normalize_model(req.model), api_key=api_key)
    except KeyError:
        raise HTTPException(404, "Unknown review session")
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(422, f"Failed to get a second opinion: {e}")


class ReviewFinishLaterRequest(BaseModel):
    # The page on screen as the reviewer left it - kept as a draft, so
    # carrying on later shows it again with these edits instead of paying
    # for a fresh reading (see review.cancel).
    markdown: str | None = None
    needs_review: bool | None = None


@app.post("/api/review/{session_id}/cancel")
def review_cancel(session_id: str, req: ReviewFinishLaterRequest | None = None):
    """"Finish later": ends the session, keeping every page approved so far
    and the page on screen as a draft; carry on from Data Store's
    Unfinished reviews (or the book's Resume conversion)."""
    req = req or ReviewFinishLaterRequest()
    try:
        return review.cancel(session_id, markdown=req.markdown, needs_review=req.needs_review)
    except KeyError:
        raise HTTPException(404, "Unknown review session")


class TTSRequest(BaseModel):
    text: str
    azure_speech_key: str | None = None  # typed into the frontend - stored only in the browser
    azure_speech_region: str | None = None


@app.post("/api/tts")
def synthesize_speech(req: TTSRequest):
    """Generates (or reuses a cached) speech audio file for `req.text` via
    Azure Speech - see tts.py. Returns {"audio_url": "/audio/<hash>.mp3"}."""
    if not req.text.strip():
        raise HTTPException(400, "text is required")
    try:
        audio_url = tts.get_or_synthesize(
            req.text, region=req.azure_speech_region, api_key=req.azure_speech_key)
    except ValueError as e:  # e.g. a region that isn't an Azure region id
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except requests.HTTPError as e:
        raise HTTPException(502, f"TTS provider error: {e}")
    return {"audio_url": audio_url}


@app.get("/api/documents")
def list_documents():
    conn = db.get_connection()
    try:
        return db.list_documents(conn)
    finally:
        conn.close()


@app.get("/api/documents/{doc_id}")
def get_document(doc_id: int):
    conn = db.get_connection()
    try:
        doc = db.get_document(conn, doc_id)
    finally:
        conn.close()
    if not doc:
        raise HTTPException(404, "Document not found")
    return doc


class UpdateDocumentRequest(BaseModel):
    markdown: str
    needs_review: bool = False
    # The text the editor opened with: when given, the save is refused if the
    # page has changed since - two people (a second reviewer, say) editing
    # the same page mustn't silently overwrite each other.
    base_markdown: str | None = None


@app.put("/api/documents/{doc_id}")
def update_document(doc_id: int, req: UpdateDocumentRequest):
    """Lets a saved page's converted text (and its "needs review" flag) be
    corrected from the Data Search tab's per-page view, after the book is
    already saved - not just during the original page-by-page review flow,
    since that's the only other place a page's text could be changed
    before this."""
    conn = db.get_connection()
    try:
        # The check and the save in one go: a save landing in between (the
        # second reviewer's, say) would otherwise be overwritten unseen.
        with db.write_lock(conn):
            if req.base_markdown is not None:
                current = db.get_document(conn, doc_id)
                if current and not db.same_text(current["markdown"], req.base_markdown):
                    raise HTTPException(409, f"Someone else changed page {current['page_number']} since you "
                                             "opened it - reload it to see their version.")
            updated = db.update_document(conn, doc_id, req.markdown, req.needs_review, commit=False)
    finally:
        conn.close()
    if not updated:
        raise HTTPException(404, "Document not found")
    return {"id": doc_id, "markdown": req.markdown, "needs_review": req.needs_review}


@app.get("/api/books")
def list_books():
    """One entry per uploaded source file (whether it needed OCR or was
    stored as-is), for browsing the library rather than searching it - see
    db.list_books()'s docstring for how "one book" is identified. Each
    entry is annotated with `resumable` - whether a page-by-page review of
    this exact book was cancelled or abandoned partway through and can be
    continued (see sources.py) - and `has_original` - whether the original
    uploaded file was retained and can be viewed/exported (see
    originals.py; false for books ingested via scripts/chunked_upload.py,
    which never goes through this app's upload endpoints) - on top of
    whatever db.list_books() itself returns (pages_stored/total_pages,
    ready_for_publish, ...)."""
    conn = db.get_connection()
    try:
        books = db.list_books(conn)
        second = {book: second_review.summary(conn, request)
                  for book, request in second_review.latest_by_book(conn).items()}
    finally:
        conn.close()
    for book in books:
        book["resumable"] = sources.exists(book["source_filename"], book["total_pages"])
        book["has_original"] = originals.exists(book["source_filename"], book["total_pages"])
        # Its latest second review (see second_review.py), or None.
        book["second_review"] = second.get((book["source_filename"], book["total_pages"]))
    return books


@app.get("/api/books/{book_id}")
def get_book(book_id: int):
    conn = db.get_connection()
    try:
        chunks = db.get_book_chunks(conn, book_id)
        if chunks:
            identity = (chunks[0]["source_filename"], chunks[0]["total_pages"])
            request = second_review.latest(conn, *identity)
            second = second_review.summary(conn, request) if request else None
            comments = second_review.comments_for_book(conn, *identity)
    finally:
        conn.close()
    if not chunks:
        raise HTTPException(404, "Book not found")
    first = chunks[0]
    return {
        "source_filename": first["source_filename"],
        "source_type": first["source_type"],
        "total_pages": first["total_pages"],
        "category": first["category"],
        "chunks": chunks,
        "second_review": second,
        # While a second reviewer has sent it back: what to fix, by page.
        "review_comments": comments,
    }


@app.delete("/api/books/{book_id}")
def delete_book(book_id: int):
    """Deletes every stored page of this book - see db.delete_book()'s
    docstring for exactly what is and isn't touched there (images are left
    alone, since one can be shared by content hash with another book). Any
    resumable source (sources.py) and retained original file (originals.py)
    for this exact book are also cleaned up here, since there's nothing
    left to resume or export once the book itself is gone."""
    conn = db.get_connection()
    try:
        identity = db.get_book_identity(conn, book_id)
        deleted = db.delete_book(conn, book_id)
    finally:
        conn.close()
    if not deleted:
        raise HTTPException(404, "Book not found")
    if identity:
        sources.delete(identity[0], identity[1])
        originals.delete(identity[0], identity[1])
    return {"deleted_pages": deleted}


class ReadyForPublishRequest(BaseModel):
    ready: bool = True


@app.post("/api/books/{book_id}/ready-for-publish")
def set_book_ready_for_publish(book_id: int, req: ReadyForPublishRequest):
    """Marks (or unmarks) a book as ready for publish - a manual, purely
    organisational flag for the person curating this library; nothing here
    actually publishes anything."""
    conn = db.get_connection()
    try:
        identity = db.get_book_identity(conn, book_id)
        if not identity:
            raise HTTPException(404, "Book not found")
        # Not while a second reviewer has it, or has sent it back (see
        # second_review.py) - it isn't final yet.
        blocked = second_review.blocker(conn, *identity) if req.ready else None
        if blocked:
            raise HTTPException(409, blocked)
        db.set_ready_for_publish(conn, identity[0], identity[1], req.ready)
    finally:
        conn.close()
    return {"ready_for_publish": req.ready}


class SetBookLabelRequest(BaseModel):
    key: str
    value: str


@app.put("/api/books/{book_id}/labels")
def set_book_label(book_id: int, req: SetBookLabelRequest):
    """Sets (or overwrites) one free-form key/value label on a book - see
    db.set_book_label()'s docstring for why there's no fixed key list
    enforced here; the frontend suggests common ones (publish date, media
    type, content, author/publisher) plus a custom-key option, but any
    non-empty key is accepted."""
    key = req.key.strip()
    if not key:
        raise HTTPException(400, "Label key cannot be empty")
    conn = db.get_connection()
    try:
        identity = db.get_book_identity(conn, book_id)
        if not identity:
            raise HTTPException(404, "Book not found")
        db.set_book_label(conn, identity[0], identity[1], key, req.value)
        labels = db.get_book_labels(conn, identity[0], identity[1])
    finally:
        conn.close()
    return {"labels": labels}


@app.delete("/api/books/{book_id}/labels/{key}")
def delete_book_label(book_id: int, key: str):
    conn = db.get_connection()
    try:
        identity = db.get_book_identity(conn, book_id)
        if not identity:
            raise HTTPException(404, "Book not found")
        db.delete_book_label(conn, identity[0], identity[1], key)
        labels = db.get_book_labels(conn, identity[0], identity[1])
    finally:
        conn.close()
    return {"labels": labels}


# --- Second review: a finished book sent to someone else to double-check
# before it counts as final - see second_review.py. The link the second
# reviewer is sent names a request by its token (/?second-review=<token>);
# the site password still applies, as it does to everything. ---

class SecondReviewCreate(BaseModel):
    source_filename: str
    total_pages: int
    reviewer_email: str
    requested_by: str = ""
    note: str = ""


class SecondReviewPageUpdate(BaseModel):
    markdown: str | None = None
    base_markdown: str | None = None  # the text the editor opened with (see UpdateDocumentRequest)
    checked: bool | None = None
    comment: str | None = None


class SecondReviewDecision(BaseModel):
    decided_by: str = ""
    note: str = ""


def _second_review(fn, *args, **kwargs):
    """Runs a second_review function on a fresh connection, its refusals
    answered as HTTP errors."""
    conn = db.get_connection()
    try:
        return fn(conn, *args, **kwargs)
    except second_review.ReviewError as e:
        raise HTTPException(e.status, str(e))
    finally:
        conn.close()


@app.post("/api/second-reviews")
def request_second_review(req: SecondReviewCreate):
    """Sends a book to a second reviewer, or sends it again after they sent
    it back. Not while it's still being reviewed page by page: they'd be
    checking a book that isn't finished."""
    identity = (req.source_filename, req.total_pages)
    if identity in review.open_books() or sources.exists(*identity):
        raise HTTPException(409, "Finish reviewing it page by page first - it's still under "
                                 "Unfinished reviews.")
    return _second_review(second_review.request, req.source_filename, req.total_pages,
                          req.reviewer_email, req.requested_by, req.note)


@app.get("/api/second-reviews")
def list_second_reviews():
    """Every second review still open - with the second reviewer, or sent
    back - for the card on Data Store."""
    return _second_review(second_review.open_requests)


@app.get("/api/second-reviews/{token}")
def get_second_review(token: str):
    return _second_review(second_review.view, token)


@app.get("/api/second-reviews/{token}/pages/{page_number}")
def get_second_review_page(token: str, page_number: int):
    """One page to check: its text as stored, and its scan drawn from the
    book's kept original (none for a text file)."""
    page = _second_review(second_review.page, token, page_number)
    try:
        png = second_review.scan_png(page["source_filename"], page["total_pages"], page_number)
    except Exception as e:  # a damaged original: the text can still be checked
        print(f"[second review] couldn't draw page {page_number}: {e}", flush=True)
        png = None
    return {
        **page,
        "typos": spellcheck.find_thai_typos(page["markdown"]),
        "image_base64": base64.b64encode(png).decode("ascii") if png else "",
    }


@app.put("/api/second-reviews/{token}/pages/{page_number}")
def update_second_review_page(token: str, page_number: int, req: SecondReviewPageUpdate):
    return _second_review(second_review.check_page, token, page_number, markdown=req.markdown,
                          base_markdown=req.base_markdown, checked=req.checked, comment=req.comment)


@app.post("/api/second-reviews/{token}/approve")
def approve_second_review(token: str, req: SecondReviewDecision):
    return _second_review(second_review.decide, token, "approved", req.decided_by, req.note)


@app.post("/api/second-reviews/{token}/send-back")
def send_back_second_review(token: str, req: SecondReviewDecision):
    return _second_review(second_review.decide, token, "sent_back", req.decided_by, req.note)


@app.post("/api/second-reviews/{token}/cancel")
def cancel_second_review(token: str):
    return _second_review(second_review.cancel, token)


class ResumeReviewRequest(BaseModel):
    anthropic_api_key: str | None = None  # typed into the frontend - stored only in the browser
    openai_api_key: str | None = None
    xai_api_key: str | None = None


def _resume_review(source_filename: str, total_pages: int, req: ResumeReviewRequest) -> dict:
    loaded = sources.load(source_filename, total_pages)
    api_key = None
    if loaded is not None and loaded[1].get("engine") == "vision":  # Classical OCR needs no key
        api_key = _resolve_client_key(loaded[1].get("provider"), req.anthropic_api_key,
                                      req.openai_api_key, req.xai_api_key)
    try:
        return review.resume(source_filename, total_pages, api_key=api_key)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        raise HTTPException(422, f"Failed to convert the next page: {e}")


@app.post("/api/books/{book_id}/resume")
def resume_book_review(book_id: int, req: ResumeReviewRequest):
    """Continues a page-by-page review that was cancelled or abandoned
    before every page was decided - see review.resume() for exactly what
    "resumable" means and why the original session's own API key can't
    just be reused."""
    conn = db.get_connection()
    try:
        identity = db.get_book_identity(conn, book_id)
    finally:
        conn.close()
    if not identity:
        raise HTTPException(404, "Book not found")
    return _resume_review(*identity, req)


# --- Unfinished reviews: the page-by-page reviews someone finished later (or
# simply left), listed on the Data Store tab to carry on from there. Keyed by
# (source_filename, total_pages), like every book - a review stopped before
# its first approval has no book in the library yet. ---

class UnfinishedReviewRequest(ResumeReviewRequest):
    source_filename: str
    total_pages: int


@app.get("/api/reviews/unfinished")
def list_unfinished_reviews():
    conn = db.get_connection()
    try:
        books = {(b["source_filename"], b["total_pages"]): b for b in db.list_books(conn)}
    finally:
        conn.close()
    unfinished = []
    open_now = review.open_books()
    for entry in sources.list_resumable(known_books=list(books)):
        identity = (entry["source_filename"], entry["total_pages"])
        book = books.get(identity)
        provider = entry.get("provider") or models.DEFAULT_PROVIDER
        unfinished.append({
            **entry,
            # Still open in some window (or left behind by a reload): Resume
            # takes it over here (see review.end_open_sessions).
            "open_now": identity in open_now,
            "pages_saved": book["pages_stored"] if book else 0,
            # A review started without picking a model reads with the provider's default.
            "model_name": models.display_name(provider, entry.get("model") or models.DEFAULT_MODEL_BY_PROVIDER.get(provider))
            if entry.get("engine") == "vision" else "Classical OCR",
        })
    return unfinished


@app.post("/api/reviews/resume")
def resume_unfinished_review(req: UnfinishedReviewRequest):
    return _resume_review(req.source_filename, req.total_pages, req)


@app.post("/api/reviews/discard")
def discard_unfinished_review(req: UnfinishedReviewRequest):
    """Forgets an unfinished review: its kept copy of the file and the page
    left on screen (and closes it, if it's still open somewhere). Pages
    already approved stay in the library."""
    if not sources.exists(req.source_filename, req.total_pages):
        raise HTTPException(404, "No unfinished review for that file")
    review.end_open_sessions(req.source_filename, req.total_pages)
    sources.delete(req.source_filename, req.total_pages)
    return {"discarded": True}


def _for_export(chunks: list[dict]) -> list[dict]:
    """The pages as they should leave the app - without the handwriting
    crops and "(draft transcription)" labels older conversions left in
    (see convert.without_review_clutter)."""
    return [{**c, "markdown": convert.without_review_clutter(c["markdown"])} for c in chunks]


def _book_to_markdown(chunks: list[dict]) -> str:
    chunks = _for_export(chunks)
    first = chunks[0]
    lines = [
        f"# {first['source_filename']}", "",
        f"*Category: {first['category']} · {first['total_pages']} page(s)*", "",
    ]
    for chunk in chunks:
        lines.append(f"## Page {chunk['page_number']}")
        lines.append("")
        lines.append(chunk["markdown"])
        lines.append("")
    return "\n".join(lines)


def _export_filename(source_filename: str) -> str:
    base = os.path.splitext(source_filename)[0]
    return f"{base}.md"


def _content_disposition(filename: str, disposition: str = "attachment") -> str:
    # A non-ASCII filename (very possible here - e.g. a Thai book title)
    # can't go in the plain `filename=` parameter, so it's UTF-8
    # percent-encoded per RFC 5987 in `filename*=`, with an ASCII-only
    # fallback in `filename=` for anything that doesn't support that.
    ascii_fallback = re.sub(r'[^\x20-\x7E]', "_", filename).replace('"', "'") or "export.md"
    return f"{disposition}; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename)}"


_IMAGE_LINK_RE = re.compile(r"(!\[[^\]]*\]\()(/images/[^)]+)(\))")


def _absolutize_image_links(markdown: str, request: Request) -> str:
    """Stored markdown references images by a host-relative /images/<hash>.jpg
    path (see convert.py), which resolves correctly wherever the app itself
    is being browsed from - but a downloaded .md file has no "current page"
    to resolve a relative link against, so exporting rewrites each one to a
    full URL against whatever host served this request (localhost, a
    cloudflared tunnel, ...). Opening the export elsewhere, or after this
    server has stopped running, will show broken image links - there's no
    way around that without bundling the image files with the export too."""
    base = str(request.base_url).rstrip("/")
    return _IMAGE_LINK_RE.sub(lambda m: f"{m.group(1)}{base}{m.group(2)}{m.group(3)}", markdown)


@app.get("/api/books/{book_id}/export")
def export_book(book_id: int, request: Request):
    """Downloads one book's full chunk set as a single concatenated
    markdown file, in page order - the only way any converted text leaves
    the database as an actual file (it's otherwise stored purely as text
    in SQLite, never written to disk - see the README's "Where is the
    output .md saved?" note)."""
    conn = db.get_connection()
    try:
        chunks = db.get_book_chunks(conn, book_id)
    finally:
        conn.close()
    if not chunks:
        raise HTTPException(404, "Book not found")
    markdown = _absolutize_image_links(_book_to_markdown(chunks), request)
    filename = _export_filename(chunks[0]["source_filename"])
    return Response(
        content=markdown, media_type="text/markdown",
        headers={"Content-Disposition": _content_disposition(filename)},
    )


@app.get("/api/books/{book_id}/export/docx")
def export_book_docx(book_id: int):
    """Word export of a finished book - unlike Export .md (available any
    time, for working copies), only once the book is ready to hand on: every
    page stored (a cancelled review leaves gaps), none still flagged "Needs
    review", and marked ready for publish. Checked here, not just by the
    button's state, since the button's counts are only as fresh as the last
    book-list refresh (see CONTEXT.md's note on live badge updates)."""
    conn = db.get_connection()
    try:
        chunks = db.get_book_chunks(conn, book_id)
        if not chunks:
            raise HTTPException(404, "Book not found")
        ready = db.get_ready_for_publish(conn, chunks[0]["source_filename"], chunks[0]["total_pages"])
        blocked = second_review.blocker(conn, chunks[0]["source_filename"], chunks[0]["total_pages"])
    finally:
        conn.close()
    missing = chunks[0]["total_pages"] - len(chunks)
    flagged = sum(1 for c in chunks if c["needs_review"])
    if missing:
        raise HTTPException(409, f"{missing} page(s) haven't been converted yet - resume the review first.")
    if flagged:
        raise HTTPException(409, f"{flagged} page(s) still need review - check and save them first.")
    if blocked:
        raise HTTPException(409, blocked)
    if not ready:
        raise HTTPException(409, "Mark this book ready for publish first.")
    filename = os.path.splitext(chunks[0]["source_filename"])[0] + ".docx"
    return Response(
        content=book_docx.book_to_docx(_for_export(chunks)),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": _content_disposition(filename)},
    )


@app.get("/api/books/{book_id}/export/docx-draft")
def export_book_docx_draft(book_id: int):
    """A Word working copy of a book at any stage - the same .md -> .docx
    conversion as export_book_docx above, with none of its checks, but marked
    DRAFT (see book_docx.book_to_docx) so it can't be mistaken for the
    finished export."""
    conn = db.get_connection()
    try:
        chunks = db.get_book_chunks(conn, book_id)
    finally:
        conn.close()
    if not chunks:
        raise HTTPException(404, "Book not found")
    filename = os.path.splitext(chunks[0]["source_filename"])[0] + "_draft.docx"
    return Response(
        content=book_docx.book_to_docx(_for_export(chunks), draft=True),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": _content_disposition(filename)},
    )


def _serve_original(book_id: int, disposition: str) -> FileResponse:
    conn = db.get_connection()
    try:
        identity = db.get_book_identity(conn, book_id)
    finally:
        conn.close()
    if identity is None:
        raise HTTPException(404, "Book not found")
    source_filename, total_pages = identity
    path = originals.load(source_filename, total_pages)
    if path is None:
        raise HTTPException(404, "No original file was retained for this book")
    media_type = mimetypes.guess_type(source_filename)[0] or "application/octet-stream"
    return FileResponse(
        path, media_type=media_type,
        headers={"Content-Disposition": _content_disposition(source_filename, disposition)},
    )


@app.get("/api/books/{book_id}/original")
def view_book_original(book_id: int):
    """Streams the original uploaded file for inline viewing (e.g. a PDF
    opened in the browser's own viewer) rather than a forced download -
    see export_book_original for the download variant, and originals.py
    for what is and isn't retained."""
    return _serve_original(book_id, "inline")


@app.get("/api/books/{book_id}/original/export")
def export_book_original(book_id: int):
    """Downloads the exact original file this book was uploaded from, if
    one was retained - see originals.py."""
    return _serve_original(book_id, "attachment")


@app.get("/api/search")
def search(q: str):
    conn = db.get_connection()
    try:
        return db.search(conn, q)
    finally:
        conn.close()


# --- Data Generation ---
#
# Two output modes, picked by `output_mode`:
#   - "copy_paste": pure retrieval, no model call (book_compiler.compile_copy_paste).
#   - "generative": build new material around the matched sources, in one of
#     four mutually-exclusive `generative_mode`s - "text" (default) and
#     "flow" both return markdown (book_compiler.compile_book); "image" and
#     "video" return generated media (content_studio.py). Each replaces the
#     others rather than stacking, since e.g. "video" already produces its
#     own script text internally - there's no separate "text" output to add
#     on top of it.
#
# Runs as a background job, same reasoning and pattern as /api/upload:
# image generation and especially video assembly (LLM call + image-API call
# + TTS call + ffmpeg) can take long enough that a single request risks the
# same tunnel-timeout problem uploads once hit.

def _content_log(job_id: str, message: str):
    print(f"[generate {job_id[:8]}] {message}", flush=True)
    with _jobs_lock:
        _job_logs.setdefault(job_id, []).append(message)


def _run_content_job(job_id: str, instruction: str, output_mode: str, generative_mode: str | None,
                      provider: str | None, model: str | None, anthropic_api_key: str | None,
                      openai_api_key: str | None, azure_speech_key: str | None,
                      azure_speech_region: str | None, xai_api_key: str | None = None):
    conn = db.get_connection()
    try:
        if output_mode == "copy_paste":
            _content_log(job_id, "Retrieving matching source material...")
            result = {"kind": "text", **book_compiler.compile_copy_paste(instruction, conn)}
        elif output_mode == "generative":
            mode = generative_mode or "text"
            if mode in ("text", "flow"):
                _content_log(job_id, "Generating content...")
                api_key = _resolve_client_key(provider, anthropic_api_key, openai_api_key, xai_api_key)
                result = {"kind": "text", **book_compiler.compile_book(
                    instruction, conn, provider=provider, model=model, api_key=api_key, mode=mode)}
            elif mode == "image":
                _content_log(job_id, "Generating image...")
                image_key = _resolve_client_key("openai", anthropic_api_key, openai_api_key)
                result = {"kind": "image", **content_studio.generate_image(instruction, conn, api_key=image_key)}
            elif mode == "video":
                _content_log(job_id, "Writing narration script...")
                text_key = _resolve_client_key(provider, anthropic_api_key, openai_api_key, xai_api_key)
                image_key = _resolve_client_key("openai", anthropic_api_key, openai_api_key)
                result = {"kind": "video", **content_studio.generate_video(
                    instruction, conn, text_provider=provider, text_model=model, text_api_key=text_key,
                    image_api_key=image_key, azure_speech_key=azure_speech_key,
                    azure_speech_region=azure_speech_region)}
            else:
                raise ValueError(f"Unknown generative_mode {mode!r} - expected 'text', 'flow', 'image', or 'video'")
        else:
            raise ValueError(f"Unknown output_mode {output_mode!r} - expected 'copy_paste' or 'generative'")
        _content_log(job_id, "Done.")
        _set_job(job_id, status="done", result=result)
    except ValueError as e:
        _content_log(job_id, f"ERROR: {e}")
        _set_job(job_id, status="error", code=400, detail=str(e))
    except RuntimeError as e:
        _content_log(job_id, f"ERROR: {e}")
        _set_job(job_id, status="error", code=503, detail=str(e))
    except Exception as e:
        _content_log(job_id, f"ERROR: {e}")
        _set_job(job_id, status="error", code=502, detail=f"Content generation failed: {e}")
    finally:
        conn.close()


class ContentGenerateRequest(BaseModel):
    instruction: str
    output_mode: str  # "copy_paste" or "generative"
    generative_mode: str | None = None  # "text" (default), "flow", "image", or "video" - generative only
    provider: str | None = None  # "anthropic" (default), "openai" or "xai" - picks the text model
    model: str | None = None
    anthropic_api_key: str | None = None  # typed into the frontend - stored only in the browser
    openai_api_key: str | None = None
    xai_api_key: str | None = None
    azure_speech_key: str | None = None  # only used by generative_mode "video"
    azure_speech_region: str | None = None


@app.post("/api/generate")
def start_content_generation(req: ContentGenerateRequest):
    job_id = uuid.uuid4().hex
    _set_job(job_id, status="processing")
    threading.Thread(
        target=_run_content_job,
        args=(job_id, req.instruction, req.output_mode, req.generative_mode, req.provider,
              models.normalize_model(req.model),  # trimmed; blank -> the provider's default
              req.anthropic_api_key, req.openai_api_key, req.azure_speech_key, req.azure_speech_region,
              req.xai_api_key),
        daemon=True,
    ).start()
    return {"job_id": job_id, "status": "processing"}


@app.get("/api/generate/{job_id}")
def content_generation_status(job_id: str):
    return _job_status_response(job_id, "Unknown content-generation job")


# --- QnA: handwritten question slips (see qna.py) ---
#
# Upload renders and transcribes every page as a background job (same job/poll
# pattern as /api/upload - a 60-page document takes several minutes). Pages are
# saved one by one as they finish, so the QnA tab can show and review early
# pages while the rest are still running.

def _qna_log(job_id: str, message: str):
    print(f"[qna {job_id[:8]}] {message}", flush=True)
    with _jobs_lock:
        _job_logs.setdefault(job_id, []).append(message)


def _qna_api_key(provider: str, anthropic_api_key: str | None, openai_api_key: str | None = None,
                 xai_api_key: str | None = None) -> str | None:
    """The key for the provider reading this document's slips. Checked at
    request time rather than letting every page of a background job fail
    one by one."""
    key = _resolve_client_key(provider, anthropic_api_key, openai_api_key, xai_api_key)
    if not (key or os.environ.get(models.API_KEY_ENV_VAR[provider])):
        name = models.PROVIDER_NAME[provider]
        raise HTTPException(400, f"QnA with this model needs an {name} API key - add one in the API Keys panel.")
    return key  # None -> the client reads the backend's own environment


def _qna_provider(provider: str | None) -> str:
    provider = (provider or "anthropic").strip().lower()
    if provider not in models.API_KEY_ENV_VAR:
        raise HTTPException(400, f"Unknown provider {provider!r} - expected 'anthropic', 'openai' or 'xai'.")
    return provider


# document_id -> the job currently transcribing it. At most one per document:
# a page stays 'pending' while its model call is in flight, so a second job
# started meanwhile (a double-clicked Retry, two open tabs) would select and
# pay for the very same pages again. Guarded by _jobs_lock.
_active_qna_jobs: dict[int, str] = {}


def _run_qna_job(job_id: str, document_id: int, api_key: str | None, pdf_path: str | None = None):
    try:
        try:
            if pdf_path:
                _qna_log(job_id, "Splitting the PDF into page images...")
                total = qna.render_pages(pdf_path, document_id)
                _qna_log(job_id, f"{total} page(s) ready - transcribing with {qna.reader_name(document_id)}...")
            succeeded, failed = qna.transcribe_document(
                document_id, api_key, log=lambda message: _qna_log(job_id, message))
        except Exception as e:
            _qna_log(job_id, f"ERROR: {e}")
            _set_job(job_id, status="error", code=422, detail=f"QnA transcription failed: {e}")
            return
        finally:
            if pdf_path and os.path.exists(pdf_path):
                os.unlink(pdf_path)
        _qna_log(job_id, f"Done: {succeeded} page(s) transcribed, {failed} failed"
                 + (" - use 'Retry failed pages' to try those again." if failed else "."))
        _set_job(job_id, status="done", result={"document_id": document_id, "succeeded": succeeded, "failed": failed})
    finally:
        with _jobs_lock:
            if _active_qna_jobs.get(document_id) == job_id:
                del _active_qna_jobs[document_id]


def _start_qna_job(document_id: int, api_key: str | None, pdf_path: str | None = None) -> tuple[str, bool]:
    """Starts transcribing `document_id`, unless a job already is - then
    returns that job's id instead, so the caller can follow it. Returns
    (job_id, started_new_job)."""
    with _jobs_lock:
        running = _active_qna_jobs.get(document_id)
        if running is not None:
            return running, False
        job_id = uuid.uuid4().hex
        _jobs[job_id] = {"status": "processing"}
        _active_qna_jobs[document_id] = job_id
    threading.Thread(target=_run_qna_job, args=(job_id, document_id, api_key, pdf_path), daemon=True).start()
    return job_id, True


@app.post("/api/qna/upload")
async def qna_upload(file: UploadFile = File(...), provider: str | None = Form(None),
                     model: str | None = Form(None), anthropic_api_key: str | None = Form(None),
                     openai_api_key: str | None = Form(None), xai_api_key: str | None = Form(None)):
    """Reads every page with `provider`/`model` (default Claude Opus 5.5),
    which the document keeps - a retry later uses the same model."""
    if os.path.splitext(file.filename or "")[1].lower() != ".pdf":
        raise HTTPException(400, "QnA only accepts PDF files.")
    provider = _qna_provider(provider)
    model = models.normalize_model(model) or models.DEFAULT_MODEL_BY_PROVIDER[provider]
    # Only the listed models: the slips need one known to return their
    # structured fields, and a model of another provider would fail every page.
    if model not in {entry["id"] for entry in models.MODELS[provider]}:
        raise HTTPException(400, f"{model} isn't one of the {models.PROVIDER_NAME[provider]} models QnA "
                                 "can use - pick one from the list.")
    api_key = _qna_api_key(provider, anthropic_api_key, openai_api_key, xai_api_key)
    pdf_path = await run_in_threadpool(_save_upload, file, ".pdf")
    try:
        total_pages = qna.pdf_page_count(pdf_path)
    except Exception as e:
        os.unlink(pdf_path)
        raise HTTPException(400, f"Could not read {file.filename} as a PDF: {e}")

    conn = db.get_connection()
    try:
        document_id = db.create_qna_document(conn, file.filename, total_pages, provider=provider, model=model)
    finally:
        conn.close()
    job_id, _ = _start_qna_job(document_id, api_key, pdf_path)  # a brand-new document - always a new job
    return {"job_id": job_id, "document_id": document_id, "status": "processing"}


class QnATranscribeRequest(BaseModel):
    anthropic_api_key: str | None = None  # typed into the frontend - stored only in the browser
    openai_api_key: str | None = None
    xai_api_key: str | None = None


@app.post("/api/qna/documents/{document_id}/transcribe")
def qna_retry(document_id: int, req: QnATranscribeRequest):
    """Transcribes whatever is still pending or failed (a page that errored,
    or a job lost to a server restart) with the model the document was
    uploaded with. Never re-sends a page already in review/done. If this
    document is already being transcribed, returns that job
    (`already_running: true`) instead of starting a second one."""
    conn = db.get_connection()
    try:
        document = db.get_qna_document(conn, document_id)
    finally:
        conn.close()
    if not document:
        raise HTTPException(404, "QnA document not found")
    api_key = _qna_api_key(_qna_provider(document.get("provider")), req.anthropic_api_key,
                           req.openai_api_key, req.xai_api_key)
    job_id, started = _start_qna_job(document_id, api_key)
    return {"job_id": job_id, "status": "processing", "already_running": not started}


@app.get("/api/qna/jobs/{job_id}")
def qna_job_status(job_id: str):
    return _job_status_response(job_id, "Unknown QnA job")


@app.get("/api/qna/documents")
def qna_list_documents():
    conn = db.get_connection()
    try:
        return db.list_qna_documents(conn)
    finally:
        conn.close()


@app.get("/api/qna/documents/{document_id}")
def qna_get_document(document_id: int):
    conn = db.get_connection()
    try:
        document = db.get_qna_document(conn, document_id)
        if not document:
            raise HTTPException(404, "QnA document not found")
        pages = [{**{k: v for k, v in p.items() if k != "ai_json"}, "unsure": qna.unsure_count(p["text"])}
                 for p in db.list_qna_pages(conn, document_id)]
        return {**document, "pages": pages}
    finally:
        conn.close()


def _qna_page_response(page: dict) -> dict:
    """One page for the review panel: without the raw model answer, plus the
    unsure-word count and Thai spelling flags for the two fields the editor
    underlines (same pythainlp check the Data Store review uses - see
    spellcheck.py). Typos are only computed here, per page, not for the whole
    page list - a dictionary suggestion lookup per flagged word is too slow
    to run for every page of a 60-page document just to draw the dropdown."""
    return {**{k: v for k, v in page.items() if k != "ai_json"},
            "unsure": qna.unsure_count(page["text"]),
            "typos": spellcheck.find_thai_typos(page["text"] + "\n" + page["clean"])}


@app.get("/api/qna/pages/{page_id}")
def qna_get_page(page_id: int):
    conn = db.get_connection()
    try:
        page = db.get_qna_page(conn, page_id)
    finally:
        conn.close()
    if not page:
        raise HTTPException(404, "QnA page not found")
    return _qna_page_response(page)


class QnAPageUpdateRequest(BaseModel):
    text: str
    clean: str
    fixes: str
    notes: str
    status: str  # "review" or "done"


@app.put("/api/qna/pages/{page_id}")
def qna_update_page(page_id: int, req: QnAPageUpdateRequest):
    conn = db.get_connection()
    try:
        try:
            updated = db.update_qna_page(conn, page_id, req.text, req.clean, req.fixes, req.notes, req.status)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if not updated:
            raise HTTPException(404, "QnA page not found")
        page = db.get_qna_page(conn, page_id)
    finally:
        conn.close()
    return _qna_page_response(page)


@app.get("/api/qna/images/{document_id}/{page_number}")
def qna_page_image(document_id: int, page_number: int, kind: str = "crop"):
    path = qna.image_path(document_id, page_number, "full" if kind == "full" else "crop")
    if not os.path.isfile(path):
        raise HTTPException(404, "Image not found")
    return FileResponse(path, media_type="image/jpeg")


@app.get("/api/qna/documents/{document_id}/export")
def qna_export(document_id: int, format: str = "csv", done_only: bool = False):
    conn = db.get_connection()
    try:
        document = db.get_qna_document(conn, document_id)
        if not document:
            raise HTTPException(404, "QnA document not found")
        stem = os.path.splitext(document["source_filename"])[0]
        if format == "csv":
            body, media_type, ext = qna.export_csv(conn, document_id, done_only), "text/csv", "csv"
        elif format == "docx":
            body = qna.export_docx(conn, document_id, done_only)
            media_type, ext = "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"
        else:
            raise HTTPException(400, "format must be 'csv' or 'docx'")
    finally:
        conn.close()
    return Response(body, media_type=media_type,
                    headers={"Content-Disposition": _content_disposition(f"{stem}_qna.{ext}")})


@app.delete("/api/qna/documents/{document_id}")
def qna_delete_document(document_id: int):
    conn = db.get_connection()
    try:
        if not db.delete_qna_document(conn, document_id):
            raise HTTPException(404, "QnA document not found")
    finally:
        conn.close()
    shutil.rmtree(os.path.join(qna.QNA_DIR, str(document_id)), ignore_errors=True)
    return {"deleted": document_id}


# Serve the frontend last so it doesn't shadow the /api/* routes above.
app.mount("/", StaticFiles(directory=_FRONTEND_DIR, html=True), name="frontend")
