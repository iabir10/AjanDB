"""Structural tests for vision_ocr.py / main_vision.py using a mocked
Anthropic client - there is no ANTHROPIC_API_KEY in this environment, so
these verify JSON parsing, bbox conversion, and docx assembly wiring
without making a real network call, per the known-limitations note in ../CONTEXT.md."""
import json
from types import SimpleNamespace

from pipeline import vision_ocr


class _FakeTextBlock:
    def __init__(self, text):
        self.type = "text"
        self.text = text


class _FakeMessages:
    def __init__(self, response_text):
        self._response_text = response_text

    def create(self, **kwargs):
        return SimpleNamespace(content=[_FakeTextBlock(self._response_text)])


class _FakeAnthropic:
    def __init__(self, response_text, api_key=None):
        self.messages = _FakeMessages(response_text)
        # The default model (claude-opus-5-5) goes through the beta endpoint,
        # for the server-side refusal fallback.
        self.beta = SimpleNamespace(messages=self.messages)


class _RecordingAnthropic:
    """Records which endpoint was called with which arguments, and answers
    with `stop_reason` and a thinking block in front of the text, the way
    the current Claude models do."""
    calls = []

    def __init__(self, api_key=None, stop_reason="end_turn", text=None):
        reply = SimpleNamespace(
            stop_reason=stop_reason,
            content=[SimpleNamespace(type="thinking", thinking=""), _FakeTextBlock(text or _sample_response_json())])

        def make(endpoint):
            def create(**kwargs):
                _RecordingAnthropic.calls.append((endpoint, kwargs))
                return reply
            return SimpleNamespace(create=create)

        self.messages = make("messages")
        self.beta = SimpleNamespace(messages=make("beta"))


class _FakeOpenAIMessage:
    def __init__(self, content):
        self.content = content


class _FakeOpenAIChoice:
    def __init__(self, content):
        self.message = _FakeOpenAIMessage(content)


class _FakeOpenAICompletions:
    def __init__(self, content):
        self._content = content

    def create(self, **kwargs):
        return SimpleNamespace(choices=[_FakeOpenAIChoice(self._content)])


class _FakeOpenAIChat:
    def __init__(self, content):
        self.completions = _FakeOpenAICompletions(content)


class _FakeOpenAI:
    def __init__(self, content, api_key=None):
        self.chat = _FakeOpenAIChat(content)


def _sample_response_json():
    return json.dumps({
        "blocks": [
            {"type": "text", "language": "en", "text": "Hello", "bbox": [0.1, 0.1, 0.5, 0.2]},
            {"type": "photo", "bbox": [0.0, 0.3, 1.0, 0.6]},
            {"type": "handwriting", "text": "note", "bbox": [0.1, 0.7, 0.4, 0.8]},
        ]
    })


def _tiny_png_bytes(w=200, h=100):
    import cv2
    import numpy as np
    img = np.full((h, w, 3), 255, dtype="uint8")
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def test_extract_page_with_vision_parses_blocks_and_converts_bbox(monkeypatch):
    monkeypatch.setattr(
        vision_ocr, "Anthropic",
        lambda api_key=None: _FakeAnthropic(_sample_response_json()),
    )
    png_bytes = _tiny_png_bytes(w=200, h=100)

    blocks = vision_ocr.extract_page_with_vision(png_bytes, model="claude-sonnet-5", api_key="fake")

    assert len(blocks) == 3
    text_block = blocks[0]
    assert text_block["type"] == "text"
    assert text_block["bbox_px"] == (20, 10, 100, 20)  # 0.1*200, 0.1*100, 0.5*200, 0.2*100

    photo_block = blocks[1]
    assert photo_block["bbox_px"] == (0, 30, 200, 60)


def test_extract_page_with_vision_strips_code_fences(monkeypatch):
    fenced = "```json\n" + _sample_response_json() + "\n```"
    monkeypatch.setattr(
        vision_ocr, "Anthropic",
        lambda api_key=None: _FakeAnthropic(fenced),
    )
    png_bytes = _tiny_png_bytes()
    blocks = vision_ocr.extract_page_with_vision(png_bytes, api_key="fake")
    assert len(blocks) == 3


def test_strip_code_fences_handles_plain_json():
    raw = '{"blocks": []}'
    assert vision_ocr._strip_code_fences(raw) == raw


def test_extract_page_with_vision_raises_clear_error_when_no_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    try:
        vision_ocr.extract_page_with_vision(_tiny_png_bytes())
        assert False, "expected RuntimeError"
    except RuntimeError as e:
        assert "ANTHROPIC_API_KEY" in str(e)


def test_extract_page_with_vision_raises_clear_error_when_no_openai_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    try:
        vision_ocr.extract_page_with_vision(_tiny_png_bytes(), provider="openai")
        assert False, "expected RuntimeError"
    except RuntimeError as e:
        assert "OPENAI_API_KEY" in str(e)


def test_extract_page_with_vision_uses_openai_when_provider_selected(monkeypatch):
    monkeypatch.setattr(
        vision_ocr, "OpenAI",
        lambda api_key=None: _FakeOpenAI(_sample_response_json()),
    )
    png_bytes = _tiny_png_bytes(w=200, h=100)

    blocks = vision_ocr.extract_page_with_vision(
        png_bytes, provider="openai", model="gpt-4o", api_key="fake")

    assert len(blocks) == 3
    assert blocks[0]["bbox_px"] == (20, 10, 100, 20)


def test_extract_page_with_vision_defaults_openai_model_when_omitted(monkeypatch):
    seen = {}

    class _RecordingOpenAI:
        def __init__(self, api_key=None):
            pass

        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    seen["model"] = kwargs["model"]
                    return SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content=_sample_response_json()))]
                    )

    monkeypatch.setattr(vision_ocr, "OpenAI", _RecordingOpenAI)
    vision_ocr.extract_page_with_vision(_tiny_png_bytes(), provider="openai", api_key="fake")
    assert seen["model"] == "gpt-6.2-sol"


def test_openai_calls_use_max_completion_tokens_with_room_for_reasoning(monkeypatch):
    """OpenAI's current models are reasoning models: they reject max_tokens,
    and reasoning counts against the limit - 4096 could cut a page off."""
    seen = {}

    def create(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=_sample_response_json(), refusal=None), finish_reason="stop")])

    monkeypatch.setattr(vision_ocr, "OpenAI", lambda api_key=None: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    vision_ocr.extract_page_with_vision(_tiny_png_bytes(), provider="openai", model="gpt-6-luna", api_key="fake")
    assert "max_tokens" not in seen
    assert seen["max_completion_tokens"] >= 16000


def _openai_answering(**choice):
    def create(**kwargs):
        defaults = {"message": SimpleNamespace(content=_sample_response_json(), refusal=None),
                    "finish_reason": "stop"}
        return SimpleNamespace(choices=[SimpleNamespace(**{**defaults, **choice})])
    return lambda api_key=None: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def test_openai_cut_off_or_refused_page_raises_a_clear_error(monkeypatch):
    import pytest
    monkeypatch.setattr(vision_ocr, "OpenAI", _openai_answering(finish_reason="length"))
    with pytest.raises(RuntimeError, match="cut off"):
        vision_ocr.extract_page_with_vision(_tiny_png_bytes(), provider="openai", api_key="fake")
    monkeypatch.setattr(vision_ocr, "OpenAI", _openai_answering(
        message=SimpleNamespace(content=None, refusal="I can't help with that.")))
    with pytest.raises(RuntimeError, match="declined"):
        vision_ocr.extract_page_with_vision(_tiny_png_bytes(), provider="openai", api_key="fake")


def test_claude_models_with_a_server_side_fallback_get_it_and_others_dont(monkeypatch):
    monkeypatch.setattr(vision_ocr, "Anthropic", _RecordingAnthropic)
    _RecordingAnthropic.calls = []
    for model in ("claude-opus-5-5", "claude-fable-5-2", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-sonnet-4-6"):
        blocks = vision_ocr.extract_page_with_vision(_tiny_png_bytes(), model=model, api_key="fake")
        assert len(blocks) == 3  # the thinking block in front of the text is skipped
    by_model = {kwargs["model"]: (endpoint, kwargs) for endpoint, kwargs in _RecordingAnthropic.calls}
    for model in ("claude-opus-5-5", "claude-fable-5-2", "claude-sonnet-5-5"):
        endpoint, kwargs = by_model[model]
        assert endpoint == "beta" and kwargs["fallbacks"] == "default"
        assert kwargs["betas"] == ["server-side-fallback-2026-07-01"]
    for model in ("claude-haiku-5-5", "claude-sonnet-4-6"):  # no server-side fallback for these
        endpoint, kwargs = by_model[model]
        assert endpoint == "messages" and "fallbacks" not in kwargs
    assert all(kwargs["max_tokens"] >= 16000 for _, kwargs in _RecordingAnthropic.calls)


def test_claude_refusal_or_cut_off_raises_a_clear_error(monkeypatch):
    import pytest
    monkeypatch.setattr(vision_ocr, "Anthropic", lambda api_key=None: _RecordingAnthropic(stop_reason="refusal"))
    with pytest.raises(RuntimeError, match="declined"):
        vision_ocr.extract_page_with_vision(_tiny_png_bytes(), api_key="fake")
    monkeypatch.setattr(vision_ocr, "Anthropic", lambda api_key=None: _RecordingAnthropic(
        stop_reason="max_tokens", text='{"blocks": [{"type": "text", "te'))
    with pytest.raises(RuntimeError, match="cut off"):
        vision_ocr.extract_page_with_vision(_tiny_png_bytes(), api_key="fake")


class _RecordingXai:
    """xAI through the OpenAI SDK: records the client's address and the
    Responses API call, and answers like a Responses API response."""
    calls = []

    def __init__(self, api_key=None, base_url=None, status="completed", output=None, text=None,
                 incomplete_reason=None):
        _RecordingXai.calls.append(("client", {"api_key": api_key, "base_url": base_url}))
        reply = SimpleNamespace(
            status=status, output=output or [],
            output_text=_sample_response_json() if text is None else text,
            incomplete_details=SimpleNamespace(reason=incomplete_reason) if incomplete_reason else None)

        def create(**kwargs):
            _RecordingXai.calls.append(("responses.create", kwargs))
            return reply
        self.responses = SimpleNamespace(create=create)


def test_xai_reads_a_page_through_its_responses_api_without_storing_it(monkeypatch):
    _RecordingXai.calls = []
    monkeypatch.setattr(vision_ocr, "OpenAI", _RecordingXai)
    blocks = vision_ocr.extract_page_with_vision(_tiny_png_bytes(), provider="xai", api_key="xai-fake")
    assert [b["type"] for b in blocks] == ["text", "photo", "handwriting"]

    (_, client), (_, request) = _RecordingXai.calls
    assert client == {"api_key": "xai-fake", "base_url": "https://api.x.ai/v1"}
    assert request["model"] == "grok-4.7"  # the default for xai
    assert request["store"] is False  # xAI would otherwise keep the page 30 days
    assert request["max_output_tokens"] >= 16000
    image, prompt = request["input"][0]["content"]
    assert image["type"] == "input_image" and image["image_url"].startswith("data:image/png;base64,")
    assert prompt == {"type": "input_text", "text": vision_ocr.PROMPT}


def test_xai_uses_its_own_key_from_the_environment(monkeypatch):
    import pytest
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="XAI_API_KEY is not set"):
        vision_ocr.extract_page_with_vision(_tiny_png_bytes(), provider="xai")
    _RecordingXai.calls = []
    monkeypatch.setattr(vision_ocr, "OpenAI", _RecordingXai)
    monkeypatch.setenv("XAI_API_KEY", "from-env")
    vision_ocr.extract_page_with_vision(_tiny_png_bytes(), provider="xai", model="grok-4.3")
    assert _RecordingXai.calls[0][1]["api_key"] == "from-env"
    assert _RecordingXai.calls[1][1]["model"] == "grok-4.3"


def test_xai_cut_off_or_refused_page_raises_a_clear_error(monkeypatch):
    import pytest
    monkeypatch.setattr(vision_ocr, "OpenAI", lambda api_key=None, base_url=None: _RecordingXai(
        status="incomplete", text='{"blocks": [{"type": "te', incomplete_reason="max_output_tokens"))
    with pytest.raises(RuntimeError, match="cut off"):
        vision_ocr.extract_page_with_vision(_tiny_png_bytes(), provider="xai", api_key="fake")
    monkeypatch.setattr(vision_ocr, "OpenAI", lambda api_key=None, base_url=None: _RecordingXai(
        status="incomplete", text="", incomplete_reason="content_filter"))
    with pytest.raises(RuntimeError, match="declined"):
        vision_ocr.extract_page_with_vision(_tiny_png_bytes(), provider="xai", api_key="fake")
    refusal = SimpleNamespace(content=[SimpleNamespace(type="refusal", refusal="I can't help with that.")])
    monkeypatch.setattr(vision_ocr, "OpenAI", lambda api_key=None, base_url=None: _RecordingXai(
        output=[refusal], text=""))
    with pytest.raises(RuntimeError, match="declined to transcribe this page: I can't help with that."):
        vision_ocr.extract_page_with_vision(_tiny_png_bytes(), provider="xai", api_key="fake")


def test_prompt_asks_for_one_block_per_paragraph_and_the_unsure_words():
    prompt = vision_ocr.PROMPT
    assert "ONE BLOCK PER PARAGRAPH" in prompt
    assert "indented" in prompt  # what marks a new paragraph
    assert '"unsure"' in prompt


def test_prompt_keeps_the_pages_lines_and_punctuation():
    """The text is checked beside the scan line by line, so it keeps the
    page's own line breaks and every punctuation mark as printed (the book's
    paragraphs are joined back up later - see paragraphs.reflow)."""
    prompt = vision_ocr.PROMPT
    assert "line N of \"text\" is line N of that block on the page" in prompt
    assert "Don't join wrapped lines" in prompt
    assert "Keep punctuation exactly as printed" in prompt and "add none" in prompt
    assert "ธรรมเทศนา" not in prompt  # words split at a line's end are no longer mended here
    # A phrase space a line's end hides is marked, so the book can put it back.
    assert "end that line with one space" in prompt


def test_extract_page_with_vision_rejects_unknown_provider():
    try:
        vision_ocr.extract_page_with_vision(_tiny_png_bytes(), provider="bogus", api_key="fake")
        assert False, "expected ValueError"
    except ValueError as e:
        assert "bogus" in str(e)


def test_extract_page_with_vision_repairs_stray_backslash_in_transcribed_text(monkeypatch):
    # A real failure mode: the model transcribes text containing a literal
    # backslash (e.g. "C:\Users\..." or a fraction written "1\2") without
    # doubling it for JSON - raw json.loads rejects this outright with
    # "Invalid \escape", even though a human reader knows exactly what was
    # meant. This is deliberately *not* valid JSON (constructed by hand,
    # not via json.dumps) to reproduce that exact failure.
    broken = '{"blocks": [{"type": "text", "language": "en", ' \
             '"text": "see C:\\Users\\notes", "bbox": [0.1, 0.1, 0.5, 0.2]}]}'
    monkeypatch.setattr(
        vision_ocr, "Anthropic",
        lambda api_key=None: _FakeAnthropic(broken),
    )
    blocks = vision_ocr.extract_page_with_vision(_tiny_png_bytes(), api_key="fake")
    assert len(blocks) == 1
    assert "C:" in blocks[0]["text"] and "Users" in blocks[0]["text"]


def test_extract_page_with_vision_raises_clear_error_on_unparseable_response(monkeypatch):
    monkeypatch.setattr(
        vision_ocr, "Anthropic",
        lambda api_key=None: _FakeAnthropic("This is not JSON at all."),
    )
    try:
        vision_ocr.extract_page_with_vision(_tiny_png_bytes(), api_key="fake")
        assert False, "expected ValueError"
    except ValueError as e:
        assert "wasn't valid JSON" in str(e)
        assert "This is not JSON" in str(e)


def test_extract_page_with_vision_repairs_unescaped_quote_in_transcribed_text(monkeypatch):
    # Real failure mode reported in production: the model transcribes text
    # containing a literal double quote (a quoted phrase, a unit mark)
    # without escaping it, which json.loads reads as ending the string
    # early - it then chokes on the real JSON that follows with a
    # misleading "Expecting ',' delimiter" error far from the actual
    # mistake. Deliberately hand-built (not via json.dumps) to reproduce
    # that exact failure.
    broken = '{"blocks": [{"type": "text", "language": "en", ' \
             '"text": "He said "stop" and left.", "bbox": [0.1, 0.1, 0.5, 0.2]}]}'
    monkeypatch.setattr(
        vision_ocr, "Anthropic",
        lambda api_key=None: _FakeAnthropic(broken),
    )
    blocks = vision_ocr.extract_page_with_vision(_tiny_png_bytes(), api_key="fake")
    assert len(blocks) == 1
    assert blocks[0]["text"] == 'He said "stop" and left.'


def test_extract_page_with_vision_repairs_unescaped_quote_at_end_of_text(monkeypatch):
    # The trickiest case for the quote-repair heuristic: a content quote
    # immediately followed by the real closing quote and a comma, e.g. a
    # transcribed word ending in a quotation mark right before the JSON
    # value ends - two quotes in a row where only the second one is real.
    broken = '{"blocks": [{"type": "text", "language": "en", ' \
             '"text": "the sign read "EXIT"", "bbox": [0.1, 0.1, 0.5, 0.2]}]}'
    monkeypatch.setattr(
        vision_ocr, "Anthropic",
        lambda api_key=None: _FakeAnthropic(broken),
    )
    blocks = vision_ocr.extract_page_with_vision(_tiny_png_bytes(), api_key="fake")
    assert len(blocks) == 1
    assert blocks[0]["text"] == 'the sign read "EXIT"'


def test_repair_unescaped_quotes_leaves_already_valid_json_untouched():
    valid = json.dumps({"blocks": [{"type": "text", "text": 'He said "stop".'}]})
    assert vision_ocr._repair_unescaped_quotes(valid) == valid
    json.loads(vision_ocr._repair_unescaped_quotes(valid))  # still parses


def test_extract_page_with_vision_error_shows_context_near_the_actual_failure(monkeypatch):
    # The old error message only ever showed the first 300 characters of
    # the response - useless when (as in the bug report this fixes) the
    # actual mistake is hundreds of characters in, deep into transcribed
    # page text. The error should instead show text *around* where the
    # parser actually gave up.
    padding = "x" * 500
    broken = '{"blocks": [{"type": "text", "text": "' + padding + '", "bbox": [0.1, 0.1, "not-a-comma-here" 0.5, 0.2]}]}'
    monkeypatch.setattr(
        vision_ocr, "Anthropic",
        lambda api_key=None: _FakeAnthropic(broken),
    )
    try:
        vision_ocr.extract_page_with_vision(_tiny_png_bytes(), api_key="fake")
        assert False, "expected ValueError"
    except ValueError as e:
        assert "not-a-comma-here" in str(e)
        # the whole 500-char padding block shouldn't need to be dumped just
        # to show the part that's actually relevant
        assert len(str(e)) < len(broken)


class _FakeLogprobItem:
    def __init__(self, token, logprob):
        self.token = token
        self.logprob = logprob


class _FakeOpenAIChoiceWithLogprobs:
    def __init__(self, content, logprob_pairs):
        self.message = _FakeOpenAIMessage(content)
        self.logprobs = SimpleNamespace(
            content=[_FakeLogprobItem(t, lp) for t, lp in logprob_pairs])


class _FakeOpenAIWithLogprobs:
    def __init__(self, content, logprob_pairs, api_key=None):
        def create(**kwargs):
            assert kwargs.get("logprobs") is True
            return SimpleNamespace(choices=[_FakeOpenAIChoiceWithLogprobs(content, logprob_pairs)])
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))


def _tokenize_reconstructably(text):
    """Splits `text` into pieces whose concatenation reconstructs it exactly
    - not real BPE, but exercises the same char-offset-mapping logic a real
    tokenization would (see vision_ocr._blocks_with_pixel_bboxes callers'
    downstream use of these offsets in review.py)."""
    import re
    return re.findall(r"\S+|\s+", text)


def test_extract_page_with_vision_logprobs_returns_blocks_text_and_tokens(monkeypatch):
    raw = _sample_response_json()
    logprob_pairs = [(t, -0.1) for t in _tokenize_reconstructably(raw)]
    monkeypatch.setattr(
        vision_ocr, "OpenAI",
        lambda api_key=None: _FakeOpenAIWithLogprobs(raw, logprob_pairs))

    blocks, raw_text, token_logprobs = vision_ocr.extract_page_with_vision_logprobs(
        _tiny_png_bytes(w=200, h=100), api_key="fake")

    assert raw_text == raw
    assert len(blocks) == 3
    assert token_logprobs == logprob_pairs
    assert "".join(t for t, _ in token_logprobs) == raw_text  # offsets are reconstructable


def test_extract_page_with_vision_logprobs_raises_clear_error_when_no_api_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    try:
        vision_ocr.extract_page_with_vision_logprobs(_tiny_png_bytes())
        assert False, "expected RuntimeError"
    except RuntimeError as e:
        assert "OPENAI_API_KEY" in str(e)


def test_repair_invalid_escapes_leaves_valid_escapes_untouched():
    text = r'{"a": "line1\nline2", "b": "quote\"here", "c": "bad\stray"}'
    repaired = vision_ocr._repair_invalid_escapes(text)
    assert '\\n' in repaired
    assert '\\"' in repaired
    assert '\\\\stray' in repaired
    json.loads(repaired)  # doesn't raise
