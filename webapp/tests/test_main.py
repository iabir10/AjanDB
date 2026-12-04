import time

import pytest
from fastapi.testclient import TestClient

from backend import db, main as main_module, originals, sources


def _client(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test.sqlite3")
    real_get_connection = db.get_connection  # capture before patching to avoid self-reference
    monkeypatch.setattr(main_module.db, "get_connection", lambda: real_get_connection(db_path))
    return TestClient(main_module.app)


def _upload_and_wait(client, timeout=10, **kwargs):
    """Uploads now return a job id immediately (see main.py's comment on
    _jobs) - conversion happens in a background thread so no single request
    has to survive however long OCR takes. Tests poll the job endpoint just
    like the real frontend does, instead of expecting an immediate result."""
    resp = client.post("/api/upload", **kwargs)
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job_id"]

    deadline = time.time() + timeout
    while time.time() < deadline:
        poll = client.get(f"/api/upload/{job_id}")
        if poll.status_code != 200 or poll.json().get("status") != "processing":
            return poll
        time.sleep(0.05)
    raise TimeoutError(f"upload job {job_id} did not finish within {timeout}s")


def _generate_and_wait(client, timeout=10, **kwargs):
    """Same job/poll pattern as _upload_and_wait above, for
    POST /api/generate - see main.py's "Data Generation" section."""
    resp = client.post("/api/generate", **kwargs)
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job_id"]

    deadline = time.time() + timeout
    while time.time() < deadline:
        poll = client.get(f"/api/generate/{job_id}")
        if poll.status_code != 200 or poll.json().get("status") != "processing":
            return poll
        time.sleep(0.05)
    raise TimeoutError(f"content-generation job {job_id} did not finish within {timeout}s")


def test_pages_carry_a_content_security_policy_without_inline_scripts(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.get("/")
    assert resp.status_code == 200
    csp = resp.headers["content-security-policy"]
    script_src = next(d for d in csp.split(";") if d.strip().startswith("script-src"))
    assert "'unsafe-inline'" not in script_src and "'unsafe-eval'" not in script_src
    assert "object-src 'none'" in csp
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_api_responses_are_nosniff(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.get("/api/books")
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_frontend_files_always_revalidate_so_an_update_is_picked_up(tmp_path, monkeypatch):
    """Regression: with no Cache-Control, a browser kept running a cached
    old app.js against the updated backend - the Model dropdown came up
    empty until a hard refresh."""
    client = _client(tmp_path, monkeypatch)
    for path in ("/", "/app.js", "/render.js", "/style.css"):
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert resp.headers.get("cache-control") == "no-cache", path
        assert "etag" in resp.headers, path  # what the revalidation compares against


def test_frontend_loads_render_helpers_before_app(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    html = client.get("/").text
    assert html.index('src="render.js"') < html.index('src="app.js"')
    assert client.get("/render.js").status_code == 200


def test_upload_and_search_roundtrip(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = _upload_and_wait(
        client,
        files={"file": ("parenting.txt", b"Tips on how to raise a child with patience.", "text/plain")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source_filename"] == "parenting.txt"
    assert body["category"] == "Uncategorized"  # no API key in test env -> falls back
    chunk = body["chunks"][0]
    assert chunk["page_number"] == 1
    assert chunk["confidence"] is None
    assert chunk["needs_review"] is False

    search_resp = client.get("/api/search", params={"q": "child"})
    assert search_resp.status_code == 200
    results = search_resp.json()
    assert any(r["id"] == chunk["id"] for r in results)


def test_upload_job_log_reports_per_page_progress(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)

    resp = client.post(
        "/api/upload",
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    job_id = resp.json()["job_id"]

    # poll at least once while still processing, to check the "processing"
    # branch also carries whatever log lines exist so far
    import time
    seen_processing = False
    deadline = time.time() + 10
    while time.time() < deadline:
        poll = client.get(f"/api/upload/{job_id}")
        body = poll.json()
        assert "log" in body
        if body.get("status") == "processing":
            seen_processing = True
        if body.get("status") == "done":
            break
        time.sleep(0.02)

    assert body["status"] == "done"
    assert body["log"][0] == "Starting: book.pdf (engine=classical, provider=default)"
    assert "Converting page 1/3..." in body["log"]
    assert "Converting page 2/3..." in body["log"]
    assert "Converting page 3/3..." in body["log"]
    assert body["log"][-1] == "Done: saved 3 chunk(s), category 'Uncategorized'"


def test_upload_rejects_unsupported_extension(tmp_path, monkeypatch):
    # This is checked before a job is even created, so it's still a plain
    # synchronous 400 on the POST itself - no polling involved.
    client = _client(tmp_path, monkeypatch)
    resp = client.post(
        "/api/upload",
        files={"file": ("data.xyz", b"stuff", "application/octet-stream")},
    )
    assert resp.status_code == 400


def test_upload_rejects_unknown_engine(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = _upload_and_wait(
        client,
        files={"file": ("note.txt", b"hello", "text/plain")},
        data={"engine": "bogus"},
    )
    # engine only matters for PDFs; a .txt upload never reaches the check
    assert resp.status_code == 200


def test_upload_unknown_job_id_returns_404(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.get("/api/upload/not-a-real-job-id")
    assert resp.status_code == 404


def test_resolve_client_key_picks_matching_provider():
    resolve = main_module._resolve_client_key
    assert resolve(None, "sk-ant-ak", "sk-ok") == "sk-ant-ak"  # default provider is anthropic
    assert resolve("anthropic", "sk-ant-ak", "sk-ok") == "sk-ant-ak"
    assert resolve("openai", "sk-ant-ak", "sk-ok") == "sk-ok"
    assert resolve("openai", "sk-ant-ak", None) is None
    assert resolve("xai", "sk-ant-ak", "sk-ok", "xai-grok-key") == "xai-grok-key"
    assert resolve("xai", "sk-ant-ak", "sk-ok") is None  # never another provider's key


def test_unfinished_reviews_are_listed_resumed_and_discarded(tmp_path, monkeypatch):
    import make_test_pdf
    client = _client(tmp_path, monkeypatch)
    built = make_test_pdf.build(str(tmp_path / "fixture.pdf"))
    with open(built, "rb") as f:
        started = client.post("/api/review/start", files={"file": ("slips.pdf", f, "application/pdf")},
                              data={"engine": "classical", "langs": "eng+tha", "category": "Notes"})
    assert started.status_code == 200, started.text

    # Finish later, with the page on screen as the reviewer left it.
    stopped = client.post(f"/api/review/{started.json()['session_id']}/cancel",
                          json={"markdown": "Corrected by hand.", "needs_review": False})
    assert stopped.status_code == 200 and stopped.json()["draft_kept"] is True

    [entry] = client.get("/api/reviews/unfinished").json()
    assert {k: entry[k] for k in ("source_filename", "total_pages", "next_page", "has_draft",
                                  "pages_saved", "model_name", "open_now")} == {
        "source_filename": "slips.pdf", "total_pages": 3, "next_page": 1, "has_draft": True,
        "pages_saved": 0, "model_name": "Classical OCR", "open_now": False}

    # Carried on from the list - nothing approved yet, so there's no book to resume from.
    # A Classical OCR review needs no key, so a bad one in the browser doesn't matter.
    resumed = client.post("/api/reviews/resume", json={"source_filename": "slips.pdf", "total_pages": 3,
                                                       "anthropic_api_key": "not a key at all"})
    assert resumed.status_code == 200, resumed.text
    page = resumed.json()["page"]
    assert (page["page_number"], page["markdown"], page["from_draft"]) == (1, "Corrected by hand.", True)
    # Open now (say the browser was reloaded): listed as such.
    assert client.get("/api/reviews/unfinished").json()[0]["open_now"] is True

    # Finished later once more (no body: the kept page stays as it was), then let go.
    assert client.post(f"/api/review/{resumed.json()['session_id']}/cancel").status_code == 200
    assert client.post("/api/reviews/discard", json={"source_filename": "slips.pdf", "total_pages": 3}).status_code == 200
    assert client.get("/api/reviews/unfinished").json() == []
    for path in ("/api/reviews/discard", "/api/reviews/resume"):
        assert client.post(path, json={"source_filename": "slips.pdf", "total_pages": 3}).status_code == 404


def test_check_client_key_for_xai_catches_only_another_providers_key():
    """xAI's docs give no key format, so any well-formed paste is accepted -
    but an Anthropic or OpenAI key in the xAI field is caught."""
    check = main_module._check_client_key
    assert check("xai", "  xai-abc123 ") == "xai-abc123"
    assert check("xai", "anything-without-spaces") == "anything-without-spaces"
    with pytest.raises(main_module.InvalidClientKey, match="looks like an Anthropic key"):
        check("xai", "sk-ant-api03-abc")
    with pytest.raises(main_module.InvalidClientKey, match="looks like an OpenAI key"):
        check("xai", "sk-proj-abc")
    with pytest.raises(main_module.InvalidClientKey, match="The xAI key .* spaces or line breaks"):
        check("xai", PASTED_TERMINAL_TEXT)


def test_upload_with_grok_sends_the_xai_key(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    captured = {}

    def fake_pdf_to_markdown_vision(pdf_path, provider=None, model=None, api_key=None, dpi=200, progress=None):
        captured.update(provider=provider, model=model, api_key=api_key)
        return [{"page_number": 1, "markdown": "vision text", "confidence": 90.0, "needs_review": False}]

    monkeypatch.setattr(main_module.convert, "pdf_to_markdown_vision", fake_pdf_to_markdown_vision)
    monkeypatch.setattr(main_module.categorize, "suggest_category", lambda *a, **kw: "Books")
    import pymupdf as fitz
    doc = fitz.open()
    doc.new_page()
    pdf_bytes = doc.tobytes()
    doc.close()
    resp = _upload_and_wait(
        client, files={"file": ("blank.pdf", pdf_bytes, "application/pdf")},
        data={"engine": "vision", "provider": "xai", "model": "grok-4.3", "xai_api_key": "xai-browser-key",
              "anthropic_api_key": "sk-ant-not-this-one"})
    assert resp.status_code == 200, resp.text
    assert captured == {"provider": "xai", "model": "grok-4.3", "api_key": "xai-browser-key"}


PASTED_TERMINAL_TEXT = "Resolving deltas: 100% (12/12), done."


@pytest.mark.parametrize("provider,key,message", [
    ("openai", PASTED_TERMINAL_TEXT, "spaces or line breaks"),
    ("openai", "Resolving", "starts with 'Resolvin'"),
    ("openai", "sk-ant-api03-abc", "looks like an Anthropic key"),
    ("anthropic", "sk-proj-abc", "looks like an OpenAI key"),
    ("anthropic", "sk-ant-api03-abc\nsk-ant-api03-def", "spaces or line breaks"),
])
def test_check_client_key_explains_obvious_paste_mistakes(provider, key, message):
    with pytest.raises(main_module.InvalidClientKey, match=message):
        main_module._check_client_key(provider, key)


def test_check_client_key_accepts_real_key_shapes_and_trims_whitespace():
    check = main_module._check_client_key
    assert check("openai", "  sk-proj-abc123\n") == "sk-proj-abc123"
    assert check("openai", "sk-svcacct-abc") == "sk-svcacct-abc"
    assert check("anthropic", "sk-ant-api03-abc") == "sk-ant-api03-abc"
    assert check("anthropic", "   ") is None and check("openai", None) is None


def test_upload_rejects_pasted_terminal_text_as_an_openai_key_up_front(tmp_path, monkeypatch):
    """Regression for the 'Error code: 401 ... Incorrect API key provided:
    Resolvin...' report: the request now fails immediately with a message
    saying what's wrong, and no job (or provider call) is started."""
    client = _client(tmp_path, monkeypatch)
    started = []
    monkeypatch.setattr(main_module.threading, "Thread", lambda *a, **kw: started.append(1))
    resp = client.post(
        "/api/upload",
        files={"file": ("scan.pdf", b"%PDF-1.4", "application/pdf")},
        data={"engine": "vision", "provider": "openai", "openai_api_key": PASTED_TERMINAL_TEXT})
    assert resp.status_code == 400
    assert "OpenAI key" in resp.json()["detail"] and "spaces or line breaks" in resp.json()["detail"]
    assert started == []


def test_a_malformed_key_for_the_unused_provider_is_ignored(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = _upload_and_wait(
        client,
        files={"file": ("notes.txt", b"plain text", "text/plain")},
        data={"engine": "vision", "provider": "anthropic", "anthropic_api_key": "sk-ant-ok",
              "openai_api_key": PASTED_TERMINAL_TEXT})
    assert resp.status_code == 200, resp.text


def test_generate_image_reports_a_malformed_openai_key_as_a_job_error(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    called = []
    monkeypatch.setattr(main_module.content_studio, "generate_image", lambda *a, **kw: called.append(1))
    resp = _generate_and_wait(client, json={
        "instruction": "a topic", "output_mode": "generative", "generative_mode": "image",
        "openai_api_key": PASTED_TERMINAL_TEXT})
    assert resp.status_code == 400
    assert "OpenAI key" in resp.json()["detail"]
    assert called == []


def test_upload_vision_engine_succeeds_with_browser_supplied_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    client = _client(tmp_path, monkeypatch)

    captured = {}

    def fake_pdf_to_markdown_vision(pdf_path, provider=None, model=None, api_key=None, dpi=200, progress=None):
        captured["api_key"] = api_key
        return [{"page_number": 1, "markdown": "vision text", "confidence": 90.0, "needs_review": False}]

    monkeypatch.setattr(main_module.convert, "pdf_to_markdown_vision", fake_pdf_to_markdown_vision)

    import pymupdf as fitz
    pdf_path = tmp_path / "blank.pdf"
    doc = fitz.open()
    doc.new_page()
    doc.save(str(pdf_path))
    doc.close()

    with open(pdf_path, "rb") as f:
        resp = _upload_and_wait(
            client,
            files={"file": ("blank.pdf", f, "application/pdf")},
            data={"engine": "vision", "anthropic_api_key": "sk-ant-browser-key-123"},
        )
    assert resp.status_code == 200
    assert captured["api_key"] == "sk-ant-browser-key-123"


def test_upload_pdf_with_vision_engine_returns_503_without_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    import pymupdf as fitz

    pdf_path = tmp_path / "blank.pdf"
    doc = fitz.open()
    doc.new_page()
    doc.save(str(pdf_path))
    doc.close()

    client = _client(tmp_path, monkeypatch)
    with open(pdf_path, "rb") as f:
        resp = _upload_and_wait(
            client,
            files={"file": ("blank.pdf", f, "application/pdf")},
            data={"engine": "vision"},
        )
    assert resp.status_code == 503
    assert "ANTHROPIC_API_KEY" in resp.json()["detail"]


def test_models_endpoint_lists_the_catalog_and_defaults(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    body = client.get("/api/models").json()
    assert [p["id"] for p in body["providers"]] == ["anthropic", "openai", "xai"]
    for provider in ("anthropic", "openai", "xai"):
        ids = [m["id"] for m in body["models"][provider]]
        assert body["defaults"][provider] == ids[0]
        for entry in body["models"][provider]:
            # Short enough that the dropdown fits beside its "Model" label (a
            # long label once pushed it onto a line of its own); the detail
            # belongs in the description shown under the picker.
            assert len(entry["label"]) <= 40, entry["label"]
            assert entry["description"], entry["id"]
    assert body["defaults"] == {"anthropic": "claude-opus-5-5", "openai": "gpt-6.2-sol", "xai": "grok-4.7"}
    assert body["checked"]  # the list's age is shown under the picker
    every_id = {m["id"] for entries in body["models"].values() for m in entries}
    # OpenAI shuts GPT-4o / GPT-4.1 down on 14 Jan 2027 - never offer them.
    assert not any(i.startswith(("gpt-4o", "gpt-4.1", "gpt-5")) for i in every_id)
    assert {"claude-fable-5-2", "gpt-6.2-astra"} <= every_id  # each provider's most capable
    # The models to read handwriting with - the Data Store form names them
    # when another is picked (GPT-6 Luna once kept only the pictures of a
    # page's handwritten slips, which GPT-6.2 Sol read).
    for provider in ("anthropic", "openai", "xai"):
        assert body["models"][provider][0].get("handwriting") is True, provider  # the recommended one
    handwriting = {m["id"] for entries in body["models"].values() for m in entries if m.get("handwriting")}
    assert {"claude-fable-5-2", "gpt-6.2-astra"} <= handwriting
    assert not handwriting & {"gpt-6-luna", "claude-haiku-5-5", "grok-4.3"}
    assert body["retiring"] and not any(main_module.models.is_retiring(i) for i in every_id)


@pytest.mark.parametrize("model_id,retiring", [
    ("gpt-4o", True), ("gpt-4o-mini", True), ("gpt-4o-2024-11-20", True), ("gpt-4.1-mini", True),
    ("gpt-5", True), ("gpt-5-nano", True), ("o3-pro", True), ("GPT-4o ", True),
    ("gpt-5.4", False), ("gpt-6.2-sol", False), ("gpt-6-luna", False), ("o4-mini", False),
    ("claude-opus-5-5", False), ("", False), (None, False),
])
def test_is_retiring_covers_a_family_but_not_other_versions(model_id, retiring):
    assert main_module.models.is_retiring(model_id) is retiring


def test_upload_pdf_with_vision_engine_passes_the_chosen_model_through(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    captured = {}

    def fake_pdf_to_markdown_vision(pdf_path, provider=None, model=None, api_key=None, dpi=200, progress=None):
        captured["provider"], captured["model"] = provider, model
        return [{"page_number": 1, "markdown": "vision text", "confidence": 90.0, "needs_review": False}]

    monkeypatch.setattr(main_module.convert, "pdf_to_markdown_vision", fake_pdf_to_markdown_vision)
    import pymupdf as fitz
    doc = fitz.open()
    doc.new_page()
    pdf_bytes = doc.tobytes()
    doc.close()
    resp = _upload_and_wait(
        client, files={"file": ("blank.pdf", pdf_bytes, "application/pdf")},
        data={"engine": "vision", "provider": "anthropic", "model": "  claude-opus-5-5 ",
              "anthropic_api_key": "sk-ant-browser-key-123"})
    assert resp.status_code == 200, resp.text
    assert captured == {"provider": "anthropic", "model": "claude-opus-5-5"}


def test_review_start_passes_the_chosen_model_through(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    captured = {}

    def fake_start(pdf_path, filename, **kwargs):
        captured.update(kwargs)
        import os
        os.unlink(pdf_path)
        return {"session_id": "s", "total_pages": 1, "page": {}, "log": []}

    monkeypatch.setattr(main_module.review, "start", fake_start)
    resp = client.post("/api/review/start", files={"file": ("scan.pdf", b"%PDF-1.4", "application/pdf")},
                       data={"engine": "vision", "provider": "openai", "model": "gpt-4.1",
                             "openai_api_key": "sk-browser"})
    assert resp.status_code == 200, resp.text
    assert (captured["provider"], captured["model"]) == ("openai", "gpt-4.1")
    # Blank -> None, so the provider's default applies downstream.
    resp = client.post("/api/review/start", files={"file": ("scan.pdf", b"%PDF-1.4", "application/pdf")},
                       data={"engine": "vision", "provider": "openai", "model": "   ", "openai_api_key": "sk-browser"})
    assert resp.status_code == 200 and captured["model"] is None


def test_upload_pdf_with_vision_engine_passes_dpi_through(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    captured = {}

    def fake_pdf_to_markdown_vision(pdf_path, provider=None, model=None, api_key=None, dpi=200, progress=None):
        captured["dpi"] = dpi
        return [{"page_number": 1, "markdown": "vision text", "confidence": 90.0, "needs_review": False}]

    monkeypatch.setattr(main_module.convert, "pdf_to_markdown_vision", fake_pdf_to_markdown_vision)

    import pymupdf as fitz
    pdf_path = tmp_path / "blank.pdf"
    doc = fitz.open()
    doc.new_page()
    doc.save(str(pdf_path))
    doc.close()

    with open(pdf_path, "rb") as f:
        resp = _upload_and_wait(
            client,
            files={"file": ("blank.pdf", f, "application/pdf")},
            data={"engine": "vision", "anthropic_api_key": "sk-ant-browser-key-123", "dpi": "500"},
        )
    assert resp.status_code == 200
    assert captured["dpi"] == 500


def test_upload_pdf_with_vision_engine_reports_out_of_range_dpi_as_a_job_error(tmp_path, monkeypatch):
    # /api/upload accepts the request immediately (status is checked via
    # a background job - see _upload_and_wait's docstring), so an
    # out-of-range dpi can't be a request-time 400 the way it is for
    # /api/review/start: the conversion runs after the initial response
    # already went out, and the error only surfaces once the job polls as
    # failed (see _run_upload_job's ValueError branch, code=400).
    client = _client(tmp_path, monkeypatch)

    import pymupdf as fitz
    pdf_path = tmp_path / "blank.pdf"
    doc = fitz.open()
    doc.new_page()
    doc.save(str(pdf_path))
    doc.close()

    with open(pdf_path, "rb") as f:
        resp = _upload_and_wait(
            client,
            files={"file": ("blank.pdf", f, "application/pdf")},
            data={"engine": "vision", "anthropic_api_key": "sk-ant-browser-key-123", "dpi": "99"},
        )
    assert resp.status_code == 400
    assert "dpi" in resp.json()["detail"]


def test_get_document_404_for_missing_id(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.get("/api/documents/999")
    assert resp.status_code == 404


def test_get_document_returns_stored_markdown(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    upload_resp = _upload_and_wait(
        client,
        files={"file": ("note.md", b"# Hello", "text/markdown")},
    )
    doc_id = upload_resp.json()["chunks"][0]["id"]

    resp = client.get(f"/api/documents/{doc_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["markdown"] == "# Hello"
    assert body["source_filename"] == "note.md"


# --- Editing a saved page from Data Search (PUT /api/documents/{doc_id}) ---

def test_update_document_changes_markdown_and_clears_needs_review(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    upload_resp = _upload_and_wait(
        client,
        files={"file": ("note.md", b"# Hello", "text/markdown")},
    )
    doc_id = upload_resp.json()["chunks"][0]["id"]

    resp = client.put(f"/api/documents/{doc_id}",
                       json={"markdown": "# Corrected", "needs_review": False})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"id": doc_id, "markdown": "# Corrected", "needs_review": False}

    saved = client.get(f"/api/documents/{doc_id}").json()
    assert saved["markdown"] == "# Corrected"
    assert saved["needs_review"] == 0


def test_update_document_shows_up_in_the_books_view(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]
    chunk_id = client.get(f"/api/books/{book_id}").json()["chunks"][0]["id"]

    client.put(f"/api/documents/{chunk_id}",
               json={"markdown": "hand-corrected text", "needs_review": False})

    chunks = client.get(f"/api/books/{book_id}").json()["chunks"]
    assert chunks[0]["markdown"] == "hand-corrected text"


def test_update_document_returns_404_for_unknown_id(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.put("/api/documents/999", json={"markdown": "text", "needs_review": False})
    assert resp.status_code == 404


def test_upload_with_explicit_category_skips_suggestion(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = _upload_and_wait(
        client,
        files={"file": ("note.md", b"# Hello", "text/markdown")},
        data={"category": "My Category"},
    )
    assert resp.json()["category"] == "My Category"


def test_upload_multi_paragraph_txt_can_produce_multiple_chunks(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    big_text = "\n\n".join(f"Paragraph {i} " + ("word " * 200) for i in range(10))
    resp = _upload_and_wait(
        client,
        files={"file": ("big.txt", big_text.encode(), "text/plain")},
    )
    chunks = resp.json()["chunks"]
    assert len(chunks) > 1
    assert [c["page_number"] for c in chunks] == list(range(1, len(chunks) + 1))


# --- Data Generation (POST /api/generate) ---

def test_generate_copy_paste_returns_no_sources_message_when_store_is_empty(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = _generate_and_wait(
        client, json={"instruction": "anything", "output_mode": "copy_paste"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["sources"] == []
    assert resp.json()["kind"] == "text"


def test_generate_copy_paste_never_needs_an_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("parenting.txt", b"Tips on how to raise a child.", "text/plain")},
    )
    resp = _generate_and_wait(
        client, json={"instruction": "raising a child", "output_mode": "copy_paste"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["sources"] == ["parenting.txt (page 1/1)"]
    assert "Tips on how to raise a child." in resp.json()["markdown"]


def test_generate_text_mode_returns_503_when_sources_match_but_no_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("parenting.txt", b"Tips on how to raise a child.", "text/plain")},
    )
    resp = _generate_and_wait(
        client, json={"instruction": "compile a book about raising a child", "output_mode": "generative"})
    assert resp.status_code == 503
    assert "ANTHROPIC_API_KEY" in resp.json()["detail"]


def test_generate_text_mode_with_openai_provider_returns_503_when_no_openai_key(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("parenting.txt", b"Tips on how to raise a child.", "text/plain")},
    )
    resp = _generate_and_wait(
        client,
        json={"instruction": "compile a book about raising a child", "output_mode": "generative",
              "provider": "openai"},
    )
    assert resp.status_code == 503
    assert "OPENAI_API_KEY" in resp.json()["detail"]


def test_generate_text_mode_succeeds_with_browser_supplied_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("parenting.txt", b"Tips on how to raise a child.", "text/plain")},
    )

    captured = {}

    def fake_compile_book(instruction, conn, provider=None, model=None, api_key=None, **kwargs):
        captured["api_key"] = api_key
        captured["mode"] = kwargs.get("mode")
        return {"markdown": "book", "sources": ["parenting.txt (page 1/1)"]}

    monkeypatch.setattr(main_module.book_compiler, "compile_book", fake_compile_book)

    resp = _generate_and_wait(
        client,
        json={"instruction": "compile a book about raising a child", "output_mode": "generative",
              "anthropic_api_key": "sk-ant-browser-key-456"},
    )
    assert resp.status_code == 200, resp.text
    assert captured["api_key"] == "sk-ant-browser-key-456"
    assert captured["mode"] == "text"  # default generative_mode
    assert resp.json()["kind"] == "text"


def test_generate_flow_mode_passes_flow_as_the_compile_book_mode(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("parenting.txt", b"Tips on how to raise a child.", "text/plain")},
    )

    captured = {}

    def fake_compile_book(instruction, conn, provider=None, model=None, api_key=None, **kwargs):
        captured["mode"] = kwargs.get("mode")
        return {"markdown": "flow", "sources": ["parenting.txt (page 1/1)"]}

    monkeypatch.setattr(main_module.book_compiler, "compile_book", fake_compile_book)

    resp = _generate_and_wait(
        client,
        json={"instruction": "raising a child", "output_mode": "generative", "generative_mode": "flow",
              "anthropic_api_key": "sk-ant-fake"},
    )
    assert resp.status_code == 200, resp.text
    assert captured["mode"] == "flow"


def test_generate_rejects_unknown_output_mode_with_400(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = _generate_and_wait(client, json={"instruction": "anything", "output_mode": "bogus"})
    assert resp.status_code == 400


def test_generate_rejects_unknown_generative_mode_with_400(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = _generate_and_wait(
        client, json={"instruction": "anything", "output_mode": "generative", "generative_mode": "bogus"})
    assert resp.status_code == 400


def test_generate_image_mode_calls_content_studio_and_returns_its_result(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)

    captured = {}

    def fake_generate_image(instruction, conn, api_key=None, **kwargs):
        captured["api_key"] = api_key
        return {"image_url": "/generated-images/abc.png", "prompt": "a prompt", "sources": []}

    monkeypatch.setattr(main_module.content_studio, "generate_image", fake_generate_image)

    resp = _generate_and_wait(
        client,
        json={"instruction": "a peaceful forest", "output_mode": "generative", "generative_mode": "image",
              "openai_api_key": "sk-browser-openai-key"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["kind"] == "image"
    assert resp.json()["image_url"] == "/generated-images/abc.png"
    assert captured["api_key"] == "sk-browser-openai-key"


def test_generate_image_mode_uses_openai_key_regardless_of_provider(tmp_path, monkeypatch):
    # image generation always needs OpenAI (Anthropic has no image API),
    # even when `provider` (which picks the *text*-mode model) is Claude.
    client = _client(tmp_path, monkeypatch)
    captured = {}

    def fake_generate_image(instruction, conn, api_key=None, **kwargs):
        captured["api_key"] = api_key
        return {"image_url": "/generated-images/abc.png", "prompt": "a prompt", "sources": []}

    monkeypatch.setattr(main_module.content_studio, "generate_image", fake_generate_image)

    resp = _generate_and_wait(
        client,
        json={"instruction": "a peaceful forest", "output_mode": "generative", "generative_mode": "image",
              "provider": "anthropic", "anthropic_api_key": "sk-ant-claude-key", "openai_api_key": "sk-openai-key"},
    )
    assert resp.status_code == 200, resp.text
    assert captured["api_key"] == "sk-openai-key"


def test_generate_image_mode_returns_503_when_content_studio_raises_runtime_error(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)

    def fake_generate_image(instruction, conn, api_key=None, **kwargs):
        raise RuntimeError("Image generation needs an OpenAI API key")

    monkeypatch.setattr(main_module.content_studio, "generate_image", fake_generate_image)

    resp = _generate_and_wait(
        client, json={"instruction": "a peaceful forest", "output_mode": "generative", "generative_mode": "image"})
    assert resp.status_code == 503
    assert "OpenAI" in resp.json()["detail"]


def test_generate_video_mode_calls_content_studio_and_returns_its_result(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)

    captured = {}

    def fake_generate_video(instruction, conn, **kwargs):
        captured.update(kwargs)
        return {"video_url": "/generated-videos/abc.mp4", "script": "narration", "image_url": "/generated-images/x.png",
                "sources": []}

    monkeypatch.setattr(main_module.content_studio, "generate_video", fake_generate_video)

    resp = _generate_and_wait(
        client,
        json={"instruction": "a short lesson", "output_mode": "generative", "generative_mode": "video",
              "anthropic_api_key": "sk-ant-claude-key", "openai_api_key": "sk-openai-key",
              "azure_speech_key": "azure-key", "azure_speech_region": "eastus"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["kind"] == "video"
    assert resp.json()["video_url"] == "/generated-videos/abc.mp4"
    assert captured["text_api_key"] == "sk-ant-claude-key"
    assert captured["image_api_key"] == "sk-openai-key"
    assert captured["azure_speech_key"] == "azure-key"
    assert captured["azure_speech_region"] == "eastus"


def test_generate_unknown_job_id_returns_404(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.get("/api/generate/not-a-real-job-id")
    assert resp.status_code == 404


# --- Page-by-page review flow (/api/review/*) ---

def _sample_pdf_bytes():
    import make_test_pdf

    import tempfile
    with tempfile.TemporaryDirectory() as d:
        path = make_test_pdf.build(f"{d}/sample.pdf")
        with open(path, "rb") as f:
            return f.read()


def _start_review(client, **extra_data):
    return client.post(
        "/api/review/start",
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha", **extra_data},
    )


def test_review_start_rejects_non_pdf(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.post(
        "/api/review/start",
        files={"file": ("note.txt", b"hello", "text/plain")},
    )
    assert resp.status_code == 400


def test_review_start_passes_auto_validate_through_to_review_start(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    captured = {}
    real_start = main_module.review.start

    def spy_start(*args, **kwargs):
        captured["auto_validate"] = kwargs.get("auto_validate")
        return real_start(*args, **kwargs)

    monkeypatch.setattr(main_module.review, "start", spy_start)

    resp = _start_review(client, auto_validate="true")
    assert resp.status_code == 200, resp.text
    assert captured["auto_validate"] is True
    client.post(f"/api/review/{resp.json()['session_id']}/cancel")

    resp2 = _start_review(client)  # omitted entirely -> defaults off
    assert resp2.status_code == 200, resp2.text
    assert captured["auto_validate"] is False
    client.post(f"/api/review/{resp2.json()['session_id']}/cancel")


def test_review_start_passes_ensemble_verify_through_to_review_start(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    captured = {}
    real_start = main_module.review.start

    def spy_start(*args, **kwargs):
        captured["ensemble_verify"] = kwargs.get("ensemble_verify")
        return real_start(*args, **kwargs)

    monkeypatch.setattr(main_module.review, "start", spy_start)

    resp = _start_review(client, ensemble_verify="true")
    assert resp.status_code == 200, resp.text
    assert captured["ensemble_verify"] is True
    client.post(f"/api/review/{resp.json()['session_id']}/cancel")

    resp2 = _start_review(client)  # omitted entirely -> defaults off
    assert resp2.status_code == 200, resp2.text
    assert captured["ensemble_verify"] is False
    client.post(f"/api/review/{resp2.json()['session_id']}/cancel")


def test_review_start_passes_dpi_through_to_review_start(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    captured = {}
    real_start = main_module.review.start

    def spy_start(*args, **kwargs):
        captured["dpi"] = kwargs.get("dpi")
        return real_start(*args, **kwargs)

    monkeypatch.setattr(main_module.review, "start", spy_start)

    resp = _start_review(client, dpi="400")
    assert resp.status_code == 200, resp.text
    assert captured["dpi"] == 400
    client.post(f"/api/review/{resp.json()['session_id']}/cancel")

    resp2 = _start_review(client)  # omitted entirely -> backend default
    assert resp2.status_code == 200, resp2.text
    assert captured["dpi"] == main_module.convert.VISION_DPI_DEFAULT
    client.post(f"/api/review/{resp2.json()['session_id']}/cancel")


def test_review_start_rejects_out_of_range_dpi(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = _start_review(client, engine="vision", provider="anthropic",
                          anthropic_api_key="fake-key", dpi="99")
    assert resp.status_code == 400


def test_review_start_returns_first_page_and_saves_nothing(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = _start_review(client)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_pages"] == 3
    assert body["page"]["page_number"] == 1
    assert body["page"]["image_base64"]

    assert client.get("/api/documents").json() == []
    client.post(f"/api/review/{body['session_id']}/cancel")  # tidy up the open session/temp file


def test_review_approve_saves_one_page_and_advances(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    session_id = _start_review(client).json()["session_id"]

    resp = client.post(f"/api/review/{session_id}/approve", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["done"] is False
    assert body["page"]["page_number"] == 2
    assert body["total_saved"] == 1

    docs = client.get("/api/documents").json()
    assert len(docs) == 1
    assert docs[0]["page_number"] == 1
    assert docs[0]["total_pages"] == 3


def test_review_approve_with_edited_markdown_is_saved_verbatim(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    session_id = _start_review(client).json()["session_id"]

    client.post(f"/api/review/{session_id}/approve", json={"markdown": "edited by human", "needs_review": True})

    docs = client.get("/api/documents").json()
    doc = client.get(f"/api/documents/{docs[0]['id']}").json()
    assert doc["markdown"] == "edited by human"
    assert doc["needs_review"] == 1


def test_review_skip_advances_without_saving(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    session_id = _start_review(client).json()["session_id"]

    resp = client.post(f"/api/review/{session_id}/skip")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["page"]["page_number"] == 2
    assert body["total_saved"] == 0
    assert client.get("/api/documents").json() == []


def test_review_full_flow_reaches_done_with_all_pages_saved(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    session_id = _start_review(client).json()["session_id"]

    client.post(f"/api/review/{session_id}/approve", json={})
    client.post(f"/api/review/{session_id}/approve", json={})
    resp = client.post(f"/api/review/{session_id}/approve", json={})

    body = resp.json()
    assert body["done"] is True
    assert body["total_saved"] == 3
    assert len(client.get("/api/documents").json()) == 3


def test_review_cancel_ends_session_and_keeps_saved_pages(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    session_id = _start_review(client).json()["session_id"]
    client.post(f"/api/review/{session_id}/approve", json={})

    resp = client.post(f"/api/review/{session_id}/cancel")
    assert resp.status_code == 200, resp.text
    assert resp.json()["total_saved"] == 1
    assert len(client.get("/api/documents").json()) == 1

    # session is gone - a further approve on it 404s
    assert client.post(f"/api/review/{session_id}/approve", json={}).status_code == 404


def test_review_unknown_session_returns_404(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.post("/api/review/not-a-real-session/approve", json={}).status_code == 404
    assert client.post("/api/review/not-a-real-session/skip").status_code == 404
    assert client.post("/api/review/not-a-real-session/cancel").status_code == 404
    assert client.post("/api/review/not-a-real-session/retry").status_code == 404
    assert client.post("/api/review/not-a-real-session/verify", json={}).status_code == 404


# --- Second-opinion verification (/api/review/{id}/verify) ---

def test_verify_returns_diff_and_agreement_ratio(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    started = _start_review(client).json()
    session_id = started["session_id"]
    original_markdown = started["page"]["markdown"]

    def fake_pdf_to_markdown_vision(pdf_path, provider=None, model=None, api_key=None, dpi=200):
        return [{"page_number": 1, "markdown": original_markdown.replace("Notes", "NOTES"),
                  "confidence": 88.0, "needs_review": False, "flagged_snippets": []}]

    monkeypatch.setattr(main_module.review.convert, "pdf_to_markdown_vision", fake_pdf_to_markdown_vision)

    resp = client.post(f"/api/review/{session_id}/verify", json={"provider": "openai", "openai_api_key": "sk-fake"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["provider"] == "openai"
    assert "NOTES" in body["second_markdown"]
    assert 0 < body["agreement_ratio"] < 100
    assert any(seg["tag"] != "equal" for seg in body["diff"])

    # verifying doesn't advance or save anything
    assert client.get("/api/documents").json() == []


def test_verify_uses_matching_provider_api_key(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    session_id = _start_review(client).json()["session_id"]

    captured = {}

    def fake_pdf_to_markdown_vision(pdf_path, provider=None, model=None, api_key=None, dpi=200):
        captured["api_key"] = api_key
        return [{"page_number": 1, "markdown": "second opinion text", "confidence": 90.0,
                  "needs_review": False, "flagged_snippets": []}]

    monkeypatch.setattr(main_module.review.convert, "pdf_to_markdown_vision", fake_pdf_to_markdown_vision)

    resp = client.post(
        f"/api/review/{session_id}/verify",
        json={"provider": "openai", "anthropic_api_key": "sk-ant-ak", "openai_api_key": "sk-ok"},
    )
    assert resp.status_code == 200, resp.text
    assert captured["api_key"] == "sk-ok"


def test_verify_sends_the_chosen_model_trimmed_and_names_it(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    session_id = _start_review(client).json()["session_id"]
    asked = []

    def fake_pdf_to_markdown_vision(pdf_path, provider=None, model=None, api_key=None, dpi=200):
        asked.append(model)
        return [{"page_number": 1, "markdown": "second opinion text", "confidence": 90.0,
                  "needs_review": False, "flagged_snippets": []}]

    monkeypatch.setattr(main_module.review.convert, "pdf_to_markdown_vision", fake_pdf_to_markdown_vision)

    resp = client.post(f"/api/review/{session_id}/verify",
                       json={"provider": "openai", "model": "  gpt-6-luna  ", "openai_api_key": "sk-fake"})
    assert resp.status_code == 200, resp.text
    assert asked == ["gpt-6-luna"]
    assert resp.json()["model"] == "gpt-6-luna"

    blank = client.post(f"/api/review/{session_id}/verify",
                        json={"provider": "openai", "model": "  ", "openai_api_key": "sk-fake"})
    assert blank.json()["model"] == main_module.models.DEFAULT_MODEL_BY_PROVIDER["openai"]  # blank -> default


def test_verify_returns_503_without_matching_api_key(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    session_id = _start_review(client).json()["session_id"]
    client.post(f"/api/review/{session_id}/approve", json={})  # advance to page 2 (needs real OCR)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    resp = client.post(f"/api/review/{session_id}/verify", json={"provider": "openai"})
    assert resp.status_code == 503
    assert "OPENAI_API_KEY" in resp.json()["detail"]


# --- Serving extracted images (/images/*) ---

def test_get_image_returns_404_for_unknown_file(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.get("/images/does-not-exist.jpg").status_code == 404


def test_get_image_rejects_path_traversal(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.get("/images/..%2F..%2Fbackend%2Fmain.py")
    assert resp.status_code == 404
    assert "def get_image" not in resp.text


def test_get_image_serves_a_real_embedded_image(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]
    chunks = client.get(f"/api/books/{book_id}").json()["chunks"]
    page3_markdown = next(c["markdown"] for c in chunks if c["page_number"] == 3)
    image_path = page3_markdown.split("](")[1].split(")")[0]

    resp = client.get(image_path)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/jpeg"
    assert resp.content[:2] == b"\xff\xd8"  # JPEG magic bytes


# --- Browsing and exporting books (/api/books*) ---

def test_list_books_returns_empty_list_when_nothing_uploaded(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.get("/api/books").json() == []


def test_list_books_groups_a_multi_page_upload_into_one_entry(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    books = client.get("/api/books").json()
    assert len(books) == 1
    assert books[0]["source_filename"] == "book.pdf"
    assert books[0]["total_pages"] == 3
    assert books[0]["pages_stored"] == 3


def test_get_book_returns_ordered_chunks(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]

    resp = client.get(f"/api/books/{book_id}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source_filename"] == "book.pdf"
    assert [c["page_number"] for c in body["chunks"]] == [1, 2, 3]


def test_get_book_returns_404_for_unknown_id(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.get("/api/books/999").status_code == 404


def test_export_book_returns_downloadable_markdown(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]

    resp = client.get(f"/api/books/{book_id}/export")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/markdown")
    assert 'filename="book.md"' in resp.headers["content-disposition"]
    assert "# book.pdf" in resp.text
    assert "## Page 1" in resp.text
    assert "## Page 3" in resp.text
    assert "Field Visit Notes" in resp.text  # page 1's actual converted text


def test_export_book_returns_404_for_unknown_id(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.get("/api/books/999/export").status_code == 404


def test_export_book_encodes_non_ascii_filename(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("หนังสือ.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]

    resp = client.get(f"/api/books/{book_id}/export")
    assert resp.status_code == 200, resp.text
    assert "filename*=UTF-8''" in resp.headers["content-disposition"]


def test_export_book_rewrites_image_links_to_absolute_urls(tmp_path, monkeypatch):
    # page 3 of the sample PDF has an embedded photo and simulated
    # handwriting - both saved as real .jpg files and referenced by a
    # host-relative /images/<hash>.jpg link in the stored markdown, which
    # only resolves correctly while browsing the app itself. Exporting
    # rewrites them to a full URL so the downloaded file's images still
    # work if opened elsewhere while this server keeps running.
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]

    resp = client.get(f"/api/books/{book_id}/export")
    assert resp.status_code == 200, resp.text
    assert "](/images/" not in resp.text  # no bare host-relative links left
    assert "](http://testserver/images/" in resp.text

    # and the image is actually fetchable at that URL
    image_url = resp.text.split("](http://testserver")[1].split(")")[0]
    image_resp = client.get(image_url)
    assert image_resp.status_code == 200
    assert image_resp.headers["content-type"] == "image/jpeg"


def test_list_books_marks_bulk_uploads_as_not_resumable(tmp_path, monkeypatch):
    # bulk /api/upload is all-or-nothing (see sources.py's docstring) -
    # nothing is ever resumable from that path.
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    assert client.get("/api/books").json()[0]["resumable"] is False


def test_list_books_marks_a_cancelled_review_as_resumable(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    started = _start_review(client).json()
    client.post(f"/api/review/{started['session_id']}/approve", json={})  # page 1 -> 2
    client.post(f"/api/review/{started['session_id']}/cancel")

    books = client.get("/api/books").json()
    assert len(books) == 1
    assert books[0]["resumable"] is True


# --- Deleting a book (DELETE /api/books/{book_id}) ---

def test_delete_book_removes_it_from_the_list(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]

    resp = client.delete(f"/api/books/{book_id}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["deleted_pages"] == 3
    assert client.get("/api/books").json() == []


def test_delete_book_returns_404_for_unknown_id(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.delete("/api/books/999").status_code == 404


def test_delete_book_also_cleans_up_its_resumable_source(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    started = _start_review(client).json()
    client.post(f"/api/review/{started['session_id']}/approve", json={})
    client.post(f"/api/review/{started['session_id']}/cancel")
    book_id = client.get("/api/books").json()[0]["id"]
    assert sources.exists("book.pdf", 3)

    resp = client.delete(f"/api/books/{book_id}")

    assert resp.status_code == 200, resp.text
    assert not sources.exists("book.pdf", 3)


def test_delete_book_also_cleans_up_its_retained_original(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]
    assert originals.exists("book.pdf", 3)

    resp = client.delete(f"/api/books/{book_id}")

    assert resp.status_code == 200, resp.text
    assert not originals.exists("book.pdf", 3)


# --- Viewing/exporting the original file (GET /api/books/{book_id}/original[/export]) ---

def test_list_books_marks_bulk_uploads_as_having_an_original(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    assert client.get("/api/books").json()[0]["has_original"] is True


def test_list_books_marks_a_review_session_as_having_an_original(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    started = _start_review(client).json()
    client.post(f"/api/review/{started['session_id']}/approve", json={})
    client.post(f"/api/review/{started['session_id']}/cancel")

    assert client.get("/api/books").json()[0]["has_original"] is True


def test_view_original_returns_the_uploaded_pdf_bytes_inline(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    pdf_bytes = _sample_pdf_bytes()
    _upload_and_wait(
        client, files={"file": ("book.pdf", pdf_bytes, "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]

    resp = client.get(f"/api/books/{book_id}/original")
    assert resp.status_code == 200, resp.text
    assert resp.content == pdf_bytes
    assert resp.headers["content-disposition"].startswith("inline;")
    assert 'filename="book.pdf"' in resp.headers["content-disposition"]


def test_export_original_returns_the_uploaded_pdf_as_a_download(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    pdf_bytes = _sample_pdf_bytes()
    _upload_and_wait(
        client, files={"file": ("book.pdf", pdf_bytes, "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]

    resp = client.get(f"/api/books/{book_id}/original/export")
    assert resp.status_code == 200, resp.text
    assert resp.content == pdf_bytes
    assert resp.headers["content-disposition"].startswith("attachment;")


def test_view_original_returns_404_for_unknown_book(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.get("/api/books/999/original").status_code == 404


def test_export_original_returns_404_for_unknown_book(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.get("/api/books/999/original/export").status_code == 404


def test_view_original_returns_404_when_nothing_was_retained(tmp_path, monkeypatch):
    # a book whose retained original was deleted out from under it (or one
    # that predates originals.py entirely) has a real book_id but no file.
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]
    originals.delete("book.pdf", 3)

    resp = client.get(f"/api/books/{book_id}/original")
    assert resp.status_code == 404
    assert "No original file was retained" in resp.json()["detail"]


# --- Ready-for-publish flag (POST /api/books/{book_id}/ready-for-publish) ---

def test_ready_for_publish_defaults_false_then_can_be_set_and_cleared(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]
    assert client.get("/api/books").json()[0]["ready_for_publish"] == 0

    resp = client.post(f"/api/books/{book_id}/ready-for-publish", json={"ready": True})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"ready_for_publish": True}
    assert client.get("/api/books").json()[0]["ready_for_publish"] == 1

    client.post(f"/api/books/{book_id}/ready-for-publish", json={"ready": False})
    assert client.get("/api/books").json()[0]["ready_for_publish"] == 0


def test_ready_for_publish_returns_404_for_unknown_id(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.post("/api/books/999/ready-for-publish", json={"ready": True})
    assert resp.status_code == 404


# --- Labels (PUT/DELETE /api/books/{book_id}/labels) ---

def test_set_book_label_adds_and_lists_it(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]

    resp = client.put(f"/api/books/{book_id}/labels", json={"key": "media type", "value": "book"})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"labels": {"media type": "book"}}
    assert client.get("/api/books").json()[0]["labels"] == {"media type": "book"}


def test_set_book_label_overwrites_an_existing_key(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]
    client.put(f"/api/books/{book_id}/labels", json={"key": "media type", "value": "book"})

    resp = client.put(f"/api/books/{book_id}/labels", json={"key": "media type", "value": "audio"})
    assert resp.json() == {"labels": {"media type": "audio"}}


def test_set_book_label_rejects_an_empty_key(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]

    resp = client.put(f"/api/books/{book_id}/labels", json={"key": "   ", "value": "book"})
    assert resp.status_code == 400


def test_set_book_label_returns_404_for_unknown_book(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.put("/api/books/999/labels", json={"key": "media type", "value": "book"})
    assert resp.status_code == 404


def test_delete_book_label_removes_just_that_key(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]
    client.put(f"/api/books/{book_id}/labels", json={"key": "media type", "value": "book"})
    client.put(f"/api/books/{book_id}/labels", json={"key": "content", "value": "QnA"})

    resp = client.delete(f"/api/books/{book_id}/labels/media type")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"labels": {"content": "QnA"}}


def test_delete_book_label_returns_404_for_unknown_book(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.delete("/api/books/999/labels/media type")
    assert resp.status_code == 404


def test_delete_book_also_removes_its_labels(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]
    client.put(f"/api/books/{book_id}/labels", json={"key": "media type", "value": "book"})

    client.delete(f"/api/books/{book_id}")

    # re-uploading the same file gets a fresh book with no leftover labels
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    assert client.get("/api/books").json()[0]["labels"] == {}


# --- Resuming an incomplete review (POST /api/books/{book_id}/resume) ---

def test_resume_endpoint_continues_from_the_cancelled_page(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    started = _start_review(client).json()
    client.post(f"/api/review/{started['session_id']}/approve", json={})  # page 1 -> 2
    client.post(f"/api/review/{started['session_id']}/cancel")
    book_id = client.get("/api/books").json()[0]["id"]

    resp = client.post(f"/api/books/{book_id}/resume", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["page"]["page_number"] == 2
    client.post(f"/api/review/{body['session_id']}/cancel")  # tidy up


def test_resume_endpoint_returns_404_for_a_book_with_nothing_resumable(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(
        client,
        files={"file": ("book.pdf", _sample_pdf_bytes(), "application/pdf")},
        data={"langs": "eng+tha"},
    )
    book_id = client.get("/api/books").json()[0]["id"]

    resp = client.post(f"/api/books/{book_id}/resume", json={})
    assert resp.status_code == 404


def test_resume_endpoint_returns_404_for_unknown_book_id(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.post("/api/books/999/resume", json={})
    assert resp.status_code == 404


def test_tts_endpoint_returns_audio_url(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    monkeypatch.setattr(
        main_module.tts, "get_or_synthesize",
        lambda text, region=None, api_key=None: "/audio/fake-hash.mp3")

    resp = client.post("/api/tts", json={"text": "Hello there"})

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"audio_url": "/audio/fake-hash.mp3"}


def test_tts_endpoint_rejects_empty_text(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.post("/api/tts", json={"text": "   "})
    assert resp.status_code == 400


def test_tts_endpoint_returns_503_without_azure_key(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    monkeypatch.delenv("AZURE_SPEECH_KEY", raising=False)
    monkeypatch.delenv("AZURE_SPEECH_REGION", raising=False)

    resp = client.post("/api/tts", json={"text": "Hello there"})

    assert resp.status_code == 503


def test_tts_endpoint_passes_browser_supplied_key_through(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    captured = {}

    def fake_get_or_synthesize(text, region=None, api_key=None):
        captured["region"] = region
        captured["api_key"] = api_key
        return "/audio/fake-hash.mp3"

    monkeypatch.setattr(main_module.tts, "get_or_synthesize", fake_get_or_synthesize)

    resp = client.post("/api/tts", json={
        "text": "Hello there",
        "azure_speech_key": "browser-key",
        "azure_speech_region": "eastus",
    })

    assert resp.status_code == 200, resp.text
    assert captured == {"region": "eastus", "api_key": "browser-key"}


def test_tts_endpoint_rejects_a_region_that_is_not_an_azure_region_id(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setattr(main_module.tts.requests, "post", lambda *a, **kw: sent.append(a))
    monkeypatch.setenv("AZURE_SPEECH_KEY", "server-key")
    resp = client.post("/api/tts", json={"text": "Uncached text", "azure_speech_region": "review.invalid/"})
    assert resp.status_code == 400
    assert "region" in resp.json()["detail"]
    assert sent == []  # the server's key never left the process


def test_audio_endpoint_serves_cached_file(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    import os
    os.makedirs(main_module.tts.AUDIO_DIR, exist_ok=True)
    with open(os.path.join(main_module.tts.AUDIO_DIR, "fake-hash.mp3"), "wb") as f:
        f.write(b"fake-mp3-bytes")

    resp = client.get("/audio/fake-hash.mp3")

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "audio/mpeg"
    assert resp.content == b"fake-mp3-bytes"


def test_audio_endpoint_404_for_missing_file(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    resp = client.get("/audio/does-not-exist.mp3")
    assert resp.status_code == 404


def test_generate_sends_the_chosen_model_trimmed(tmp_path, monkeypatch):
    """The Data Generation tab's model picker: the id arrives trimmed, and a
    blank one means the provider's default (None), as for upload and verify."""
    client = _client(tmp_path, monkeypatch)
    _upload_and_wait(client, files={"file": ("parenting.txt", b"Tips on how to raise a child.", "text/plain")})
    captured = []

    def fake_compile_book(instruction, conn, provider=None, model=None, api_key=None, **kwargs):
        captured.append((provider, model))
        return {"markdown": "book", "sources": [], "provider": provider, "model": model or "default-model"}

    monkeypatch.setattr(main_module.book_compiler, "compile_book", fake_compile_book)
    for sent in ("  claude-haiku-5-5  ", "   "):
        resp = _generate_and_wait(client, json={
            "instruction": "raising a child", "output_mode": "generative", "provider": "anthropic",
            "model": sent, "anthropic_api_key": "sk-ant-fake"})
        assert resp.status_code == 200, resp.text
    assert captured == [("anthropic", "claude-haiku-5-5"), ("anthropic", None)]
    assert resp.json()["model"] == "default-model"  # the result names who wrote it


def test_engines_setting_offers_only_the_vision_model(tmp_path, monkeypatch):
    """AJANDB_ENGINES=vision: a deployment that reads every scan with a
    vision model. The picker is told, a request without an engine gets the
    vision model, and Classical OCR is refused rather than run by mistake."""
    import os

    client = _client(tmp_path, monkeypatch)
    assert client.get("/api/models").json()["engines"] == ["classical", "vision"]  # the default

    monkeypatch.setenv("AJANDB_ENGINES", "vision")
    assert client.get("/api/models").json()["engines"] == ["vision"]
    started = {}

    def fake_start(pdf_path, filename, **kwargs):
        started.update(kwargs)
        os.unlink(pdf_path)
        return {"session_id": "s", "total_pages": 1, "page": {}, "log": []}

    monkeypatch.setattr(main_module.review, "start", fake_start)
    pdf = {"file": ("scan.pdf", b"%PDF-1.4", "application/pdf")}
    resp = client.post("/api/review/start", files=pdf, data={"anthropic_api_key": "sk-ant-browser"})
    assert resp.status_code == 200, resp.text
    assert started["engine"] == "vision"

    for route in ("/api/review/start", "/api/upload"):
        resp = client.post(route, files=pdf, data={"engine": "classical"})
        assert resp.status_code == 400, route
        assert resp.json()["detail"] == "Classical OCR is switched off on this server - use the vision model instead."


def test_upload_without_an_engine_gets_the_servers_default(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    monkeypatch.setenv("AJANDB_ENGINES", " Vision , classical")  # order = default first
    used = []

    def fake_convert(path, filename, engine=None, **kwargs):
        used.append(engine)
        return [{"page_number": 1, "markdown": "text", "confidence": 90, "needs_review": False}]

    monkeypatch.setattr(main_module.convert, "convert_to_markdown", fake_convert)
    resp = _upload_and_wait(client, files={"file": ("scan.pdf", b"%PDF-1.4", "application/pdf")},
                            data={"anthropic_api_key": "sk-ant-browser", "category": "Talks"})
    assert resp.status_code == 200, resp.text
    assert used == ["vision"]
    assert client.get("/api/models").json()["engines"] == ["vision", "classical"]


def test_review_start_keeps_the_server_answering_while_page_1_converts(tmp_path, monkeypatch):
    """Finding 8: page 1 of a review was converted on the event loop itself,
    so a vision-model call (often half a minute) froze every other request -
    another tester's pages, polls, everything. It now runs in a worker
    thread: a second request is answered while page 1 is still being read."""
    import asyncio
    import os
    import time

    import httpx

    _client(tmp_path, monkeypatch)  # the throwaway database
    timeline = {}

    def slow_start(pdf_path, filename, **kwargs):
        timeline["began"] = time.monotonic()
        time.sleep(0.6)  # page 1 at the vision model
        timeline["ended"] = time.monotonic()
        os.unlink(pdf_path)
        return {"session_id": "s", "total_pages": 1, "page": {}, "log": []}

    monkeypatch.setattr(main_module.review, "start", slow_start)

    async def two_testers():
        transport = httpx.ASGITransport(app=main_module.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            review = asyncio.create_task(client.post(
                "/api/review/start", files={"file": ("scan.pdf", b"%PDF-1.4", "application/pdf")}))
            # (With the conversion on the event loop, this loop couldn't even
            # run again until page 1 was done.)
            while "began" not in timeline:
                await asyncio.sleep(0.01)
            other = await client.get("/api/models")  # the other tester does anything at all
            timeline["answered"] = time.monotonic()
            return (await review).status_code, other.status_code

    assert asyncio.run(two_testers()) == (200, 200)
    assert timeline["answered"] < timeline["ended"], "the other request waited for page 1"


def test_exports_leave_out_the_handwriting_crops_and_draft_labels(tmp_path, monkeypatch):
    """Pages converted before handwriting was kept as plain text still hold
    the crop and its "(draft transcription)" label. No export carries them -
    a tester asked whether they'd have to delete them by hand in Word."""
    import io

    import docx

    client = _client(tmp_path, monkeypatch)
    page = ("![handwriting](/images/0123456789abcdef01234567.jpg)\n\n"
            "(draft transcription) กราบนมัสการพระอาจารย์\n\n"
            "![handwriting](/images/89abcdef0123456789abcdef.jpg)")
    conn = main_module.db.get_connection()
    try:
        main_module.db.insert_chunks(conn, "slips.pdf", "pdf", "QnA", [
            {"page_number": 1, "markdown": page, "confidence": 70, "needs_review": False}], total_pages=1)
    finally:
        conn.close()
    book_id = client.get("/api/books").json()[0]["id"]

    md = client.get(f"/api/books/{book_id}/export").text
    assert "กราบนมัสการพระอาจารย์" in md
    assert "(draft transcription)" not in md
    assert "0123456789abcdef01234567" not in md, "the crop of the part that was read is gone"
    assert "89abcdef0123456789abcdef" in md, "the part nobody typed in stays"

    draft = client.get(f"/api/books/{book_id}/export/docx-draft")
    assert draft.status_code == 200
    text = "\n".join(p.text for p in docx.Document(io.BytesIO(draft.content)).paragraphs)
    assert "กราบนมัสการพระอาจารย์" in text and "(draft transcription)" not in text


def test_saved_page_of_an_unknown_review_is_404(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.get("/api/review/no-such-session/saved-page?before=2").status_code == 404
