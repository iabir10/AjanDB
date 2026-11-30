import os

import pytest

from backend import tts


def test_voice_for_text_picks_thai_voice_for_thai_script():
    assert tts._voice_for_text("สวัสดีครับ") == tts._VOICE_THAI


def test_voice_for_text_picks_english_voice_for_latin_script():
    assert tts._voice_for_text("Hello there") == tts._VOICE_ENGLISH


def test_synthesize_raises_without_key_or_region(monkeypatch):
    monkeypatch.delenv("AZURE_SPEECH_KEY", raising=False)
    monkeypatch.delenv("AZURE_SPEECH_REGION", raising=False)
    with pytest.raises(RuntimeError):
        tts.synthesize("hello")


def test_get_or_synthesize_only_calls_provider_once_for_repeated_text(monkeypatch):
    calls = []

    def fake_synthesize(text, region=None, api_key=None):
        calls.append(text)
        return b"fake-mp3-bytes"

    monkeypatch.setattr(tts, "synthesize", fake_synthesize)

    url1 = tts.get_or_synthesize("Hello there", region="eastus", api_key="fake-key")
    url2 = tts.get_or_synthesize("Hello there", region="eastus", api_key="fake-key")

    assert url1 == url2
    assert len(calls) == 1  # second call was a cache hit, no re-synthesis
    cached_path = os.path.join(tts.AUDIO_DIR, os.path.basename(url1))
    assert os.path.exists(cached_path)
    with open(cached_path, "rb") as f:
        assert f.read() == b"fake-mp3-bytes"


def test_get_or_synthesize_different_text_produces_different_urls(monkeypatch):
    monkeypatch.setattr(tts, "synthesize", lambda text, region=None, api_key=None: b"bytes")

    url1 = tts.get_or_synthesize("First paragraph")
    url2 = tts.get_or_synthesize("Second paragraph")

    assert url1 != url2


def test_synthesize_uses_access_token_and_ssml(monkeypatch):
    """Full path through synthesize(): a fake requests.post captures the
    token-fetch and the actual TTS call, mocked the same way
    test_book_compiler.py mocks provider SDK calls - no real network call,
    no billed Azure request."""
    captured = {}

    class _FakeResponse:
        def __init__(self, text=None, content=None):
            self.text = text
            self.content = content

        def raise_for_status(self):
            pass

    def fake_post(url, headers=None, data=None, timeout=None, allow_redirects=True):
        if "issueToken" in url:
            captured["token_url"] = url
            captured["token_headers"] = headers
            captured["token_redirects"] = allow_redirects
            return _FakeResponse(text="fake-token")
        captured["tts_url"] = url
        captured["tts_headers"] = headers
        captured["tts_body"] = data
        captured["tts_redirects"] = allow_redirects
        return _FakeResponse(content=b"fake-mp3-bytes")

    monkeypatch.setattr(tts.requests, "post", fake_post)

    audio = tts.synthesize("สวัสดี", region="eastus", api_key="fake-key")

    assert audio == b"fake-mp3-bytes"
    assert captured["token_url"] == "https://eastus.api.cognitive.microsoft.com/sts/v1.0/issueToken"
    assert captured["tts_url"] == "https://eastus.tts.speech.microsoft.com/cognitiveservices/v1"
    assert captured["token_headers"]["Ocp-Apim-Subscription-Key"] == "fake-key"
    assert captured["tts_headers"]["Authorization"] == "Bearer fake-token"
    assert tts._VOICE_THAI in captured["tts_body"].decode("utf-8")
    # A redirect must never carry the subscription key/token to another host.
    assert captured["token_redirects"] is False and captured["tts_redirects"] is False


@pytest.mark.parametrize("region,expected", [
    ("eastus", "eastus"), ("southeastasia", "southeastasia"), ("East US", "eastus"),
    ("  WestEurope ", "westeurope"), ("eastus2", "eastus2"),
])
def test_normalize_region_accepts_region_ids_and_display_names(region, expected):
    assert tts.normalize_region(region) == expected


@pytest.mark.parametrize("region", [
    "review.invalid/", "evil.example.com#", "eastus.attacker.example", "user@evil.example",
    "eastus:8443", "eastus?x=", "east-us", "", "a",
])
def test_normalize_region_rejects_anything_that_could_change_the_host(region):
    with pytest.raises(ValueError):
        tts.normalize_region(region)


def test_synthesize_never_sends_the_key_for_a_malformed_region(monkeypatch):
    """Regression: region "review.invalid/" used to produce a request to host
    review.invalid carrying the Ocp-Apim-Subscription-Key header - with the
    server's own key, when the browser supplied only a region."""
    sent = []
    monkeypatch.setattr(tts.requests, "post", lambda *a, **kw: sent.append((a, kw)))
    monkeypatch.setenv("AZURE_SPEECH_KEY", "server-key")
    with pytest.raises(ValueError):
        tts.synthesize("hello", region="review.invalid/")
    assert sent == []
