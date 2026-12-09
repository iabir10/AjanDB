"""The review's automatic checks that call a second model - "Second-model
validation" and "Verify with a model ensemble" - use the API keys the
reviewer's browser sent (held in the session's memory only), not just keys
stored on the server, which a server set up to keep keys only in browsers
doesn't have. When one can't run, the page says why instead of the check
quietly not happening."""
import os

import pytest
from fastapi.testclient import TestClient

from backend import convert, ensemble_verify, main as main_module, review

ANT = "sk-ant-api03-" + "a" * 40
GPT = "sk-proj-" + "b" * 40
GROK = "xai-" + "c" * 40


@pytest.fixture(autouse=True)
def no_server_keys(monkeypatch, tmp_path):
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    def fake_extract(pdf_path, page_index):
        path = tmp_path / f"page{page_index}.pdf"
        path.write_bytes(b"%PDF-1.4")
        return str(path)

    monkeypatch.setattr(convert, "extract_single_page_pdf", fake_extract)


def _session(provider="anthropic", keys=None, engine="vision"):
    return {"session_id": "s" * 32, "provider": provider, "engine": engine, "pdf_path": "x.pdf", "dpi": 200,
            "api_keys": keys or {}, "log": []}


def _chunk():
    return {"markdown": "Page as the first model read it", "confidence": 80}


def test_second_model_validation_uses_the_browsers_key_for_another_model(monkeypatch):
    calls = []

    def fake_vision(pdf, provider, api_key, dpi):
        calls.append((provider, api_key))
        return [{"markdown": "Page as the second model read it"}]

    monkeypatch.setattr(convert, "pdf_to_markdown_vision", fake_vision)
    notes = []
    flags = review._cross_provider_disagreement_flags(_session("anthropic", {"anthropic": ANT, "openai": GPT}), 0,
                                                      _chunk(), notes)
    assert calls == [("openai", GPT)] and flags and notes == []

    calls.clear()  # GPT reading the pages, only a Grok key besides: Grok checks it
    review._cross_provider_disagreement_flags(_session("openai", {"openai": GPT, "xai": GROK}), 0, _chunk(), notes)
    assert calls == [("xai", GROK)]


def test_with_no_key_for_another_model_the_page_says_so(monkeypatch):
    monkeypatch.setattr(convert, "pdf_to_markdown_vision", lambda *a, **k: pytest.fail("no key, no call"))
    notes = []
    assert review._cross_provider_disagreement_flags(_session("anthropic", {"anthropic": ANT}), 0, _chunk(), notes) == []
    assert notes == ["Second-model validation didn't run: it needs a key for another model (GPT or Grok) under API keys."]


def test_the_servers_own_key_still_works_as_a_fallback(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", GPT)
    calls = []
    monkeypatch.setattr(convert, "pdf_to_markdown_vision",
                        lambda pdf, provider, api_key, dpi: calls.append((provider, api_key)) or [{"markdown": "x"}])
    review._cross_provider_disagreement_flags(_session("anthropic", {}), 0, _chunk(), [])
    assert calls == [("openai", GPT)]


def test_a_failed_check_says_so_without_the_key(monkeypatch):
    def failing(pdf, provider, api_key, dpi):
        raise RuntimeError(f"Error code: 401 - Incorrect API key provided: {GPT}")

    monkeypatch.setattr(convert, "pdf_to_markdown_vision", failing)
    notes = []
    review._cross_provider_disagreement_flags(_session("anthropic", {"openai": GPT}), 0, _chunk(), notes)
    assert notes[0].startswith("Second-model validation with GPT failed: Error code: 401")
    assert "b" * 20 not in notes[0]


def test_the_ensemble_uses_the_browsers_keys_and_says_which_is_missing(monkeypatch):
    calls = []

    def fake_ensemble(pdf, providers, api_keys, dpi):
        calls.append(api_keys)
        return {providers[0]: "Page as the other model read it"}

    monkeypatch.setattr(ensemble_verify, "convert_page_ensemble", fake_ensemble)
    diff = review._run_ensemble_verification(_session("anthropic", {"anthropic": ANT, "openai": GPT}), 0, _chunk(), [])
    assert calls == [{"openai": GPT}] and diff is not None

    notes = []
    assert review._run_ensemble_verification(_session("anthropic", {"anthropic": ANT}), 0, _chunk(), notes) is None
    assert notes == ["The model ensemble didn't run: it needs a GPT key under API keys."]
    notes = []
    review._run_ensemble_verification(_session("classical", {}, engine="classical"), 0, _chunk(), notes)
    assert notes == ["The model ensemble didn't run: it needs a Claude and a GPT key under API keys."]


def test_starting_and_resuming_a_review_hand_the_session_every_browser_key(tmp_path, monkeypatch):
    """...held in memory - never in what's saved to carry on later."""
    seen = {}

    def fake_start(path, filename, **kwargs):
        seen.update(kwargs)
        os.unlink(path)
        return {"session_id": "x", "total_pages": 1, "page": None, "log": [], "converted_with": {}}

    monkeypatch.setattr(review, "start", fake_start)
    client = TestClient(main_module.app)
    res = client.post("/api/review/start", files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")},
                      data={"engine": "vision", "provider": "anthropic", "anthropic_api_key": ANT,
                            "openai_api_key": GPT, "xai_api_key": "not a key"})
    assert res.status_code == 200, res.text
    assert seen["api_keys"] == {"anthropic": ANT, "openai": GPT}  # a malformed one is left out

    session = {"engine": "vision", "provider": "anthropic", "model": None, "langs": None, "category": None,
               "auto_validate": True, "ensemble_verify": True, "dpi": 200, "api_keys": {"openai": GPT}}
    assert "api_keys" not in review._resume_settings(session, next_index=1)
    assert GPT not in str(review._resume_settings(session, next_index=1))
