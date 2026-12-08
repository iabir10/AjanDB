import csv
import io
import os
import time

import pymupdf as fitz
from docx import Document
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend import db, main as main_module, qna


def _client(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test.sqlite3")
    real_get_connection = db.get_connection  # capture before patching to avoid self-reference
    monkeypatch.setattr(main_module.db, "get_connection", lambda: real_get_connection(db_path))
    return TestClient(main_module.app)


def _make_pdf(pages: int = 3) -> bytes:
    doc = fitz.open()
    for n in range(1, pages + 1):
        page = doc.new_page()
        page.insert_text((150, 200), f"Question slip {n}", fontsize=20)
        page.insert_text((150, 240), "How should I practise?", fontsize=20)
    return doc.tobytes()


def _fake_result(confidence="high", unsure=False):
    return {
        "lines": ["Dear Ajahn,", "How should I ⟦practise?⟧" if unsure else "How should I practise?"],
        "corrections": [{"line": 2, "as_written": "practis", "corrected": "practise"}],
        "greeting": "Dear Ajahn,", "question": "How should I practise?", "closing": "",
        "continues_from_previous": False, "continues_to_next": True,
        "notes": "Underlined word.", "confidence": confidence,
        "_meta": {"model": "fake", "input_tokens": 1, "output_tokens": 1},
    }


def _wait(client, job_id, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        poll = client.get(f"/api/qna/jobs/{job_id}")
        if poll.status_code != 200 or poll.json().get("status") != "processing":
            return poll
        time.sleep(0.05)
    raise TimeoutError(f"QnA job {job_id} did not finish within {timeout}s")


def _upload(client, pages=3):
    resp = client.post("/api/qna/upload", data={"anthropic_api_key": "sk-ant-test"},
                       files={"file": ("slips_2568.pdf", _make_pdf(pages), "application/pdf")})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_crop_ignores_scanner_edge_lines():
    page = Image.new("RGB", (1000, 1400), "white")
    draw = ImageDraw.Draw(page)
    for x in range(300, 600, 12):                          # "writing": thin, sparse pen strokes
        draw.line((x, 400, x + 8, 500), fill="black", width=2)
    draw.line((970, 0, 970, 1400), fill="black", width=4)  # scanner edge, inside the ignored side band
    draw.line((900, 0, 900, 1400), fill="black", width=4)  # a long line further in: still not writing
    crop = qna.crop_to_handwriting(page)
    # Only the writing (plus padding), enlarged - not stretched to the lines or the full page height.
    assert crop.width > crop.height
    assert abs(crop.width / crop.height - (296 + 2 * qna.CROP_PADDING) / (100 + 2 * qna.CROP_PADDING)) < 0.05


def test_crop_keeps_blank_page_whole():
    page = Image.new("RGB", (800, 1000), "white")
    assert qna.crop_to_handwriting(page).size == (800, 1000)


def test_to_fields_formats_review_fields():
    fields = qna.to_fields(_fake_result(unsure=True))
    assert fields["text"] == "Dear Ajahn,\nHow should I ⟦practise?⟧"
    assert fields["clean"] == "Dear Ajahn, How should I practise?"
    assert fields["fixes"] == "line 2: practis -> practise"
    assert fields["notes"] == "Underlined word. Continues on the next page."
    assert qna.unsure_count(fields["text"]) == 1


def test_upload_transcribes_every_page_and_tracks_status(tmp_path, monkeypatch):
    calls = []

    def fake_claude(full_page, crop, api_key, model=None):
        calls.append(api_key)
        if len(calls) == 2:
            raise RuntimeError("no transcription returned (stop_reason=refusal)")
        return _fake_result(confidence="low", unsure=True)

    monkeypatch.setattr(qna, "_call_claude", fake_claude)
    client = _client(tmp_path, monkeypatch)
    started = _upload(client, pages=3)
    done = _wait(client, started["job_id"])
    assert done.status_code == 200, done.text
    assert done.json()["succeeded"] == 2 and done.json()["failed"] == 1
    assert calls == ["sk-ant-test"] * 3  # the browser-supplied key reaches the model call

    docs = client.get("/api/qna/documents").json()
    assert docs == [{**docs[0], "source_filename": "slips_2568.pdf", "total_pages": 3,
                     "pending": 0, "review": 2, "done": 0, "error": 1}]

    pages = client.get(f"/api/qna/documents/{started['document_id']}").json()["pages"]
    assert [p["status"] for p in pages].count("error") == 1
    good = next(p for p in pages if p["status"] == "review")
    assert good["unsure"] == 1 and good["confidence"] == "low" and "ai_json" not in good

    # Both page images exist and are served.
    for kind in ("crop", "full"):
        img = client.get(f"/api/qna/images/{started['document_id']}/{good['page_number']}?kind={kind}")
        assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"


def test_retry_only_resends_failed_pages(tmp_path, monkeypatch):
    attempts = []

    def flaky_claude(full_page, crop, api_key, model=None):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("temporary failure")
        return _fake_result()

    monkeypatch.setattr(qna, "_call_claude", flaky_claude)
    client = _client(tmp_path, monkeypatch)
    started = _upload(client, pages=2)
    _wait(client, started["job_id"])
    assert len(attempts) == 2

    retry = client.post(f"/api/qna/documents/{started['document_id']}/transcribe",
                        json={"anthropic_api_key": "sk-ant-test"})
    result = _wait(client, retry.json()["job_id"]).json()
    assert (result["succeeded"], result["failed"]) == (1, 0)
    assert len(attempts) == 3  # only the one failed page went back to the model
    doc = client.get("/api/qna/documents").json()[0]
    assert (doc["review"], doc["error"]) == (2, 0)


def _blocking_claude(calls, release):
    """A fake model call that stays 'in flight' until `release` is set - the
    window in which a second job or a reviewer's save could interleave."""
    def fake(full_page, crop, api_key, model=None):
        calls.append(1)
        assert release.wait(10), "test never released the fake model call"
        return _fake_result()
    return fake


def _wait_for(predicate, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise TimeoutError("condition never became true")


def test_retry_while_transcribing_reuses_the_running_job(tmp_path, monkeypatch):
    """Regression: Retry during a running job used to start a second job that
    picked the same still-'pending' pages and paid for them again."""
    import threading
    calls, release = [], threading.Event()
    monkeypatch.setattr(qna, "_call_claude", _blocking_claude(calls, release))
    client = _client(tmp_path, monkeypatch)
    started = _upload(client, pages=1)
    _wait_for(lambda: calls)  # the page's model call is now in flight

    retries = [client.post(f"/api/qna/documents/{started['document_id']}/transcribe",
                           json={"anthropic_api_key": "sk-ant-test"}).json() for _ in range(2)]
    assert [r["job_id"] for r in retries] == [started["job_id"]] * 2
    assert all(r["already_running"] for r in retries)

    release.set()
    assert _wait(client, started["job_id"]).json()["succeeded"] == 1
    assert len(calls) == 1  # one paid call, not three

    # Once that job has finished, Retry starts a fresh one again.
    again = client.post(f"/api/qna/documents/{started['document_id']}/transcribe",
                        json={"anthropic_api_key": "sk-ant-test"}).json()
    assert again["job_id"] != started["job_id"] and again["already_running"] is False
    _wait(client, again["job_id"])
    assert len(calls) == 1  # nothing was left pending, so nothing was re-sent


def test_late_transcription_never_overwrites_a_reviewers_save(tmp_path, monkeypatch):
    import threading
    calls, release = [], threading.Event()
    monkeypatch.setattr(qna, "_call_claude", _blocking_claude(calls, release))
    client = _client(tmp_path, monkeypatch)
    started = _upload(client, pages=1)
    _wait_for(lambda: calls)

    page = client.get(f"/api/qna/documents/{started['document_id']}").json()["pages"][0]
    saved = client.put(f"/api/qna/pages/{page['id']}", json={
        "text": "typed by a human", "clean": "typed by a human", "fixes": "", "notes": "",
        "status": "done"})
    assert saved.status_code == 200, saved.text

    release.set()
    job = _wait(client, started["job_id"]).json()
    assert any("discarded" in line for line in job["log"])
    page = client.get(f"/api/qna/pages/{page['id']}").json()
    assert (page["status"], page["text"]) == ("done", "typed by a human")


def test_transcription_only_lands_on_pages_still_waiting_for_one(tmp_path):
    conn = db.get_connection(str(tmp_path / "t.sqlite3"))
    document_id = db.create_qna_document(conn, "slips.pdf", 2)
    fields = dict(confidence="high", text="model", clean="model", fixes="", notes="", ai_json="{}")
    page_one = db.list_qna_pages(conn, document_id)[0]
    db.update_qna_page(conn, page_one["id"], "human", "human", "", "", "done")
    assert db.save_qna_transcription(conn, document_id, 1, **fields) is False
    assert db.set_qna_page_error(conn, document_id, 1, "boom") is False
    assert db.get_qna_page(conn, page_one["id"])["text"] == "human"
    assert db.set_qna_page_error(conn, document_id, 2, "boom") is True
    assert db.save_qna_transcription(conn, document_id, 2, **fields) is True  # error -> retried OK


def test_review_edit_mark_done_and_export(tmp_path, monkeypatch):
    monkeypatch.setattr(qna, "_call_claude", lambda full_page, crop, api_key, model=None: _fake_result())
    client = _client(tmp_path, monkeypatch)
    started = _upload(client, pages=2)
    _wait(client, started["job_id"])
    document_id = started["document_id"]
    first = client.get(f"/api/qna/documents/{document_id}").json()["pages"][0]

    saved = client.put(f"/api/qna/pages/{first['id']}", json={
        "text": "Dear Ajahn,\nHow should I meditate?", "clean": "Dear Ajahn, How should I meditate?",
        "fixes": "", "notes": "Checked.", "status": "done"})
    assert saved.status_code == 200
    assert saved.json()["status"] == "done" and saved.json()["reviewed_at"]
    assert client.put(f"/api/qna/pages/{first['id']}", json={
        "text": "", "clean": "", "fixes": "", "notes": "", "status": "finished"}).status_code == 400
    assert client.put("/api/qna/pages/9999", json={
        "text": "", "clean": "", "fixes": "", "notes": "", "status": "done"}).status_code == 404

    exported = client.get(f"/api/qna/documents/{document_id}/export?format=csv")
    assert exported.status_code == 200
    assert exported.content.startswith(b"\xef\xbb\xbf")  # BOM, so Excel reads Thai correctly
    assert 'filename="slips_2568_qna.csv"' in exported.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert [(r["page"], r["status"]) for r in rows] == [("1", "done"), ("2", "review")]
    assert rows[0]["clean"] == "Dear Ajahn, How should I meditate?"
    assert rows[1]["spelling_fixes"] == "line 2: practis -> practise"

    done_only = client.get(f"/api/qna/documents/{document_id}/export?format=csv&done_only=true")
    assert len(list(csv.DictReader(io.StringIO(done_only.content.decode("utf-8-sig"))))) == 1

    docx = client.get(f"/api/qna/documents/{document_id}/export?format=docx")
    assert docx.status_code == 200
    text = "\n".join(p.text for p in Document(io.BytesIO(docx.content)).paragraphs)
    assert "Page 1  (done)" in text and "Dear Ajahn, How should I meditate?" in text
    assert client.get(f"/api/qna/documents/{document_id}/export?format=pdf").status_code == 400


def test_delete_removes_pages_and_images(tmp_path, monkeypatch):
    monkeypatch.setattr(qna, "_call_claude", lambda full_page, crop, api_key, model=None: _fake_result())
    client = _client(tmp_path, monkeypatch)
    started = _upload(client, pages=1)
    _wait(client, started["job_id"])
    image_dir = os.path.join(qna.QNA_DIR, str(started["document_id"]))
    assert os.path.isdir(image_dir)

    assert client.delete(f"/api/qna/documents/{started['document_id']}").status_code == 200
    assert client.get("/api/qna/documents").json() == []
    assert not os.path.exists(image_dir)
    assert client.delete(f"/api/qna/documents/{started['document_id']}").status_code == 404


def test_upload_rejects_missing_key_and_non_pdf(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    no_key = client.post("/api/qna/upload", files={"file": ("a.pdf", _make_pdf(1), "application/pdf")})
    assert no_key.status_code == 400 and "Anthropic API key" in no_key.json()["detail"]

    not_pdf = client.post("/api/qna/upload", data={"anthropic_api_key": "sk-ant-test"},
                          files={"file": ("a.txt", b"hello", "text/plain")})
    assert not_pdf.status_code == 400
    assert client.get("/api/qna/documents").json() == []


def test_backend_environment_key_is_enough(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env")
    monkeypatch.setattr(qna, "_call_claude", lambda full_page, crop, api_key, model=None: seen.append(api_key) or _fake_result())
    client = _client(tmp_path, monkeypatch)
    resp = client.post("/api/qna/upload", files={"file": ("a.pdf", _make_pdf(1), "application/pdf")})
    assert resp.status_code == 200
    _wait(client, resp.json()["job_id"])
    assert seen == [None]  # no browser key -> the SDK client reads the environment itself


def test_page_endpoint_flags_thai_typos_in_text_and_clean(tmp_path, monkeypatch):
    result = {**_fake_result(), "lines": ["สวัสดร ครับ", "ผู้ซึ่งฆ่าคน ๙๙๙ คน"], "greeting": "",
              "question": "สวัสดร ครับ ผู้ซึ่งฆ่าคน ๙๙๙ คน"}
    monkeypatch.setattr(qna, "_call_claude", lambda full_page, crop, api_key, model=None: result)
    client = _client(tmp_path, monkeypatch)
    started = _upload(client, pages=1)
    _wait(client, started["job_id"])
    page_id = client.get(f"/api/qna/documents/{started['document_id']}").json()["pages"][0]["id"]

    page = client.get(f"/api/qna/pages/{page_id}").json()
    assert [t["word"] for t in page["typos"]] == ["สวัสดร"]  # once, though it's in both fields; digits never flagged
    assert "สวัสดี" in page["typos"][0]["suggestions"]
    assert "ai_json" not in page
    assert client.get("/api/qna/pages/9999").status_code == 404

    fixed = client.put(f"/api/qna/pages/{page_id}", json={
        "text": "สวัสดี ครับ", "clean": "สวัสดี ครับ", "fixes": "", "notes": "", "status": "review"})
    assert fixed.json()["typos"] == []


def test_claude_request_caches_the_shared_instructions_only(monkeypatch):
    """The cache breakpoint must sit on the system prompt (identical for every
    page), not on the per-page images - top-level automatic caching would put
    it on the images, paying the cache-write premium on every call for
    content that's never read back."""
    sent = {}

    class FakeUsage:
        input_tokens, output_tokens = 9000, 600
        cache_creation_input_tokens, cache_read_input_tokens = 0, 812

    class FakeResponse:
        stop_reason, model, usage = "end_turn", "claude-opus-5-5", FakeUsage()
        parsed_output = qna.PageTranscription(**{k: v for k, v in _fake_result().items() if k != "_meta"})

    class FakeMessages:
        def parse(self, **kwargs):
            sent.update(kwargs)
            return FakeResponse()

    class FakeClient:
        def __init__(self, **kwargs):
            self.beta = type("Beta", (), {"messages": FakeMessages()})()

    monkeypatch.setattr(qna.anthropic, "Anthropic", FakeClient)
    result = qna._call_claude("AAAA", "BBBB", "sk-ant-test")

    assert sent["system"] == [{"type": "text", "text": qna.SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}]
    assert "cache_control" not in sent  # no top-level automatic caching
    assert not any("cache_control" in block for block in sent["messages"][0]["content"])
    images = [b["source"]["data"] for b in sent["messages"][0]["content"] if b["type"] == "image"]
    assert images == ["AAAA", "BBBB"]  # the full page, then the crop
    assert result["_meta"]["cache_read_input_tokens"] == 812
    assert result["_meta"]["cache_creation_input_tokens"] == 0
    # The default reader, Claude Opus 5.5: careful reading, and the
    # server-side fallback for a page declined by mistake.
    assert sent["model"] == "claude-opus-5-5"
    assert sent["output_config"] == {"effort": "high"} and sent["fallbacks"] == "default"

    # Claude Haiku 5.5 has no server-side fallback, so it isn't asked for one.
    sent.clear()
    qna._call_claude("AAAA", "BBBB", "sk-ant-test", model="claude-haiku-5-5")
    assert sent["model"] == "claude-haiku-5-5" and "fallbacks" not in sent and "betas" not in sent
    assert sent["output_config"] == {"effort": "high"}


class _FakeResponses:
    """The OpenAI SDK's Responses API, as OpenAI and xAI serve it: records
    the client and the parse() call, answers with `parsed` (or a refusal /
    an incomplete answer)."""

    def __init__(self, parsed=None, status="completed", output=None, incomplete_reason=None):
        self.clients, self.calls = [], []
        self.parsed, self.status, self.output = parsed, status, output or []
        self.incomplete_reason = incomplete_reason

    def client(self, api_key=None, base_url=None):
        from types import SimpleNamespace
        self.clients.append({"api_key": api_key, "base_url": base_url})

        def parse(**kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(
                output_parsed=self.parsed, status=self.status, output=self.output, model=kwargs["model"],
                incomplete_details=SimpleNamespace(reason=self.incomplete_reason) if self.incomplete_reason else None,
                usage=SimpleNamespace(input_tokens=5000, output_tokens=700))
        return SimpleNamespace(responses=SimpleNamespace(parse=parse))


def _transcription():
    return qna.PageTranscription(**{k: v for k, v in _fake_result().items() if k != "_meta"})


def test_gpt_and_grok_read_slips_through_the_responses_api_without_storing_them(monkeypatch):
    fake = _FakeResponses(parsed=_transcription())
    monkeypatch.setattr(qna.responses_api, "OpenAI", fake.client)

    gpt = qna._call_model("openai", "gpt-6.2-sol", "AAAA", "BBBB", "sk-openai")
    grok = qna._call_model("xai", "grok-4.7", "AAAA", "BBBB", "xai-key")

    assert fake.clients == [{"api_key": "sk-openai", "base_url": None},
                            {"api_key": "xai-key", "base_url": "https://api.x.ai/v1"}]
    for call in fake.calls:
        assert call["store"] is False  # the slips are private: nothing kept for 30 days
        assert call["instructions"] == qna.SYSTEM_PROMPT
        assert call["text_format"] is qna.PageTranscription
        images = [part["image_url"] for part in call["input"][0]["content"] if part["type"] == "input_image"]
        assert images == ["data:image/jpeg;base64,AAAA", "data:image/jpeg;base64,BBBB"]
    gpt_call, grok_call = fake.calls
    assert gpt_call["reasoning"] == {"effort": "high"}  # careful reading, as for Claude
    assert "reasoning" not in grok_call  # Grok keeps its own default (Grok 4.3 takes fewer levels)
    assert gpt["question"] == "How should I practise?" and gpt["_meta"]["provider"] == "openai"
    assert grok["_meta"] == {"provider": "xai", "model": "grok-4.7", "input_tokens": 5000, "output_tokens": 700}


def test_grok_uses_the_xai_key_from_the_environment_never_openais(monkeypatch):
    import pytest
    fake = _FakeResponses(parsed=_transcription())
    monkeypatch.setattr(qna.responses_api, "OpenAI", fake.client)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-not-for-xai")
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="XAI_API_KEY is not set"):
        qna._call_model("xai", "grok-4.7", "AAAA", "BBBB", None)
    monkeypatch.setenv("XAI_API_KEY", "xai-from-env")
    qna._call_model("xai", "grok-4.7", "AAAA", "BBBB", None)
    assert fake.clients[-1]["api_key"] == "xai-from-env"


def test_a_declined_or_cut_off_slip_is_a_clear_page_error(monkeypatch):
    import pytest
    from types import SimpleNamespace
    refusal = SimpleNamespace(content=[SimpleNamespace(type="refusal", refusal="I can't help with that.")])
    monkeypatch.setattr(qna.responses_api, "OpenAI", _FakeResponses(output=[refusal]).client)
    with pytest.raises(RuntimeError, match="declined to transcribe this page: I can't help with that."):
        qna._call_model("openai", "gpt-6.2-sol", "AAAA", "BBBB", "sk-openai")
    monkeypatch.setattr(qna.responses_api, "OpenAI", _FakeResponses(
        status="incomplete", incomplete_reason="max_output_tokens").client)
    with pytest.raises(RuntimeError, match="cut off"):
        qna._call_model("xai", "grok-4.3", "AAAA", "BBBB", "xai-key")


def test_the_model_picked_at_upload_reads_every_page_and_any_retry(tmp_path, monkeypatch):
    calls = []

    def fake_model(provider, model, full_page, crop, api_key):
        calls.append((provider, model, api_key))
        if len(calls) == 1:
            raise RuntimeError("temporary failure")
        return _fake_result()

    monkeypatch.setattr(qna, "_call_model", fake_model)
    client = _client(tmp_path, monkeypatch)
    resp = client.post("/api/qna/upload", data={"provider": "xai", "model": "grok-4.3", "xai_api_key": "xai-key",
                                                "anthropic_api_key": "sk-ant-unused"},
                       files={"file": ("slips.pdf", _make_pdf(2), "application/pdf")})
    assert resp.status_code == 200, resp.text
    _wait(client, resp.json()["job_id"])
    assert calls == [("xai", "grok-4.3", "xai-key")] * 2  # only the key for the chosen provider is sent

    doc = client.get("/api/qna/documents").json()[0]
    assert (doc["provider"], doc["model"], doc["error"]) == ("xai", "grok-4.3", 1)

    # Retry by someone else: the document's own model again, billed to the key
    # of whoever pressed Retry - the uploader's key was never stored.
    retry = client.post(f"/api/qna/documents/{doc['id']}/transcribe",
                        json={"anthropic_api_key": "sk-ant-other", "xai_api_key": "xai-key-of-user-2"})
    _wait(client, retry.json()["job_id"])
    assert calls[-1] == ("xai", "grok-4.3", "xai-key-of-user-2")
    conn = db.get_connection()  # the test's own database (see _client)
    try:
        stored = [" ".join(str(v) for v in row) for row in conn.execute("SELECT * FROM qna_documents")]
        stored += [" ".join(str(v) for v in row) for row in conn.execute("SELECT * FROM qna_pages")]
    finally:
        conn.close()
    assert not any("xai-key" in row for row in stored)  # no key in the database


def test_upload_needs_the_chosen_providers_key_and_a_known_provider(tmp_path, monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = _client(tmp_path, monkeypatch)
    pdf = ("a.pdf", _make_pdf(1), "application/pdf")
    no_key = client.post("/api/qna/upload", data={"provider": "xai", "anthropic_api_key": "sk-ant-test"},
                         files={"file": pdf})
    assert no_key.status_code == 400 and "xAI API key" in no_key.json()["detail"]
    gpt = client.post("/api/qna/upload", data={"provider": "openai"}, files={"file": pdf})
    assert gpt.status_code == 400 and "OpenAI API key" in gpt.json()["detail"]
    unknown = client.post("/api/qna/upload", data={"provider": "bogus"}, files={"file": pdf})
    assert unknown.status_code == 400 and "bogus" in unknown.json()["detail"]
    # A model of another provider (or one not listed) would fail every page - refused up front.
    mismatched = client.post("/api/qna/upload", data={"provider": "xai", "model": "claude-opus-5-5",
                                                      "xai_api_key": "xai-key"}, files={"file": pdf})
    assert mismatched.status_code == 400 and "claude-opus-5-5" in mismatched.json()["detail"]
    assert client.get("/api/qna/documents").json() == []


def test_documents_from_before_the_picker_are_read_by_claude_opus(tmp_path):
    conn = db.get_connection(str(tmp_path / "t.sqlite3"))
    document_id = db.create_qna_document(conn, "old.pdf", 1)  # no provider/model, as before
    assert qna.document_reader(db.get_qna_document(conn, document_id)) == ("anthropic", "claude-opus-5-5")


def test_a_failed_page_keeps_its_error_with_any_api_key_masked(tmp_path, monkeypatch):
    """The error is kept in the database and shown to everyone - a provider's
    message can quote part of the key, which never goes in it."""
    def failing(full_page, crop, api_key, model=None):
        raise RuntimeError("Error code: 401 - Incorrect API key provided: sk-proj-abcdef123456SECRETPART")

    monkeypatch.setattr(qna, "_call_claude", failing)
    client = _client(tmp_path, monkeypatch)
    started = _upload(client, pages=1)
    _wait(client, started["job_id"])
    conn = db.get_connection()
    try:
        error = conn.execute("SELECT error FROM qna_pages").fetchone()[0]
    finally:
        conn.close()
    assert "SECRETPART" not in error and error.startswith("Error code: 401 - Incorrect API key provided: sk-pro…")
