from types import SimpleNamespace

from backend import categorize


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


def test_suggest_category_returns_none_for_empty_text():
    assert categorize.suggest_category("") is None
    assert categorize.suggest_category("   ") is None


def test_suggest_category_returns_none_when_no_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert categorize.suggest_category("Some real document content here.") is None


def test_suggest_category_returns_none_for_unknown_provider():
    assert categorize.suggest_category("text", provider="bogus", api_key="fake") is None


def test_suggest_category_calls_anthropic_and_cleans_label(monkeypatch):
    monkeypatch.setattr(
        categorize, "Anthropic",
        lambda api_key=None: _FakeAnthropic('"Dharma Talks"'),
    )
    label = categorize.suggest_category("A talk about mindfulness.", api_key="fake")
    assert label == "Dharma Talks"


def test_suggest_category_calls_openai_when_provider_selected(monkeypatch):
    monkeypatch.setattr(
        categorize, "OpenAI",
        lambda api_key=None: _FakeOpenAI("Recipes"),
    )
    label = categorize.suggest_category(
        "Ingredients: garlic, olive oil.", provider="openai", api_key="fake")
    assert label == "Recipes"


def test_suggest_category_calls_grok_when_provider_selected(monkeypatch):
    from types import SimpleNamespace
    sent = {}

    def fake_openai(api_key=None, base_url=None):
        def create(**kwargs):
            sent.update(kwargs, base_url=base_url)
            return SimpleNamespace(output_text="Field Reports", status="completed", output=[])
        return SimpleNamespace(responses=SimpleNamespace(create=create))

    monkeypatch.setattr(categorize.responses_api, "OpenAI", fake_openai)
    label = categorize.suggest_category("Notes from the site visit.", provider="xai", api_key="xai-key")
    assert label == "Field Reports"
    assert sent["base_url"] == "https://api.x.ai/v1" and sent["store"] is False and sent["model"] == "grok-4.7"


def test_suggest_category_for_grok_needs_the_xai_key(monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-not-for-xai")
    assert categorize.suggest_category("Some text.", provider="xai") is None  # no xAI key: no guess


def test_suggest_category_strips_embedded_images_from_the_excerpt(monkeypatch):
    captured = {}

    def _capturing_create(self, **kwargs):
        captured["prompt"] = kwargs["messages"][0]["content"]
        return SimpleNamespace(content=[_FakeTextBlock("Field Notes")])

    monkeypatch.setattr(_FakeMessages, "create", _capturing_create)
    monkeypatch.setattr(categorize, "Anthropic", lambda api_key=None: _FakeAnthropic(""))

    huge_fake_base64 = "A" * 5000
    text = f"A field report about crops.\n\n![image](data:image/png;base64,{huge_fake_base64})"
    label = categorize.suggest_category(text, api_key="fake")

    assert label == "Field Notes"
    assert huge_fake_base64 not in captured["prompt"]
    assert "A field report about crops" in captured["prompt"]


def test_suggest_category_strips_embedded_image_file_links_from_the_excerpt(monkeypatch):
    captured = {}

    def _capturing_create(self, **kwargs):
        captured["prompt"] = kwargs["messages"][0]["content"]
        return SimpleNamespace(content=[_FakeTextBlock("Field Notes")])

    monkeypatch.setattr(_FakeMessages, "create", _capturing_create)
    monkeypatch.setattr(categorize, "Anthropic", lambda api_key=None: _FakeAnthropic(""))

    text = "A field report about crops.\n\n![image](/images/3f9a2b8c1d4e.jpg)"
    label = categorize.suggest_category(text, api_key="fake")

    assert label == "Field Notes"
    assert "/images/" not in captured["prompt"]
    assert "A field report about crops" in captured["prompt"]


def test_suggest_category_returns_none_when_model_call_raises(monkeypatch):
    class _BoomAnthropic:
        def __init__(self, api_key=None):
            raise RuntimeError("network error")

    monkeypatch.setattr(categorize, "Anthropic", _BoomAnthropic)
    assert categorize.suggest_category("Some content.", api_key="fake") is None


def test_category_calls_leave_room_for_the_models_reasoning(monkeypatch):
    """Regression: max_tokens=20 - the current models reason first and that
    counts against the limit, which could leave nothing for the label (every
    book quietly "Uncategorized"); OpenAI's reasoning models reject
    max_tokens outright."""
    seen = {}

    def anthropic_create(**kwargs):
        seen["anthropic"] = kwargs
        return SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking=""), _FakeTextBlock("Dhamma Talks")])

    def openai_create(**kwargs):
        seen["openai"] = kwargs
        return SimpleNamespace(choices=[_FakeOpenAIChoice("Dhamma Talks")])

    monkeypatch.setattr(categorize, "Anthropic", lambda api_key=None: SimpleNamespace(
        messages=SimpleNamespace(create=anthropic_create)))
    monkeypatch.setattr(categorize, "OpenAI", lambda api_key=None: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=openai_create))))

    assert categorize.suggest_category("text", provider="anthropic", api_key="k") == "Dhamma Talks"
    assert categorize.suggest_category("text", provider="openai", api_key="k") == "Dhamma Talks"
    assert seen["anthropic"]["max_tokens"] >= 1024
    assert seen["anthropic"]["model"] == "claude-opus-5-5"
    assert "max_tokens" not in seen["openai"] and seen["openai"]["max_completion_tokens"] >= 1024
    assert seen["openai"]["model"] == "gpt-6.2-sol"
