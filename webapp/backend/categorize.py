"""
Best-effort LLM category suggestion for a freshly-uploaded document.

Deliberately never blocks or fails the upload: no API key, a bad provider
name, a network error, or an empty response all just fall back to None, and
the caller defaults to "Uncategorized" - the label is a convenience the
uploader can always retype, not something worth failing a whole upload over.
"""
import os
import re

from anthropic import Anthropic
from openai import OpenAI

# Embedded images (see convert.py) are markdown image links to a real .jpg
# file - meaningless to an LLM as prose, so stripped before guessing a
# category from the excerpt. (Matches both the current /images/<hash>.jpg
# links and the old inline base64 data URIs, in case a database still has
# rows saved before that changed.)
_IMAGE_MARKDOWN_RE = re.compile(r"!\[([^\]]*)\]\((?:/images/[^)]*|data:image/[^)]*)\)")

from . import responses_api
from .models import API_KEY_ENV_VAR as _API_KEY_ENV_VAR  # noqa: E402
from .models import DEFAULT_MODEL_BY_PROVIDER, DEFAULT_PROVIDER  # noqa: E402 - one catalog for every feature

PROMPT_TEMPLATE = (
    "Reply with ONLY a short content-category label (2-4 words, Title Case) "
    "for the following document excerpt - e.g. \"Dharma Talks\", \"Recipes\", "
    "\"Meeting Notes\", \"Field Reports\". No punctuation, no quotes, no "
    "explanation - just the label.\n\n---\n{excerpt}"
)

_MAX_EXCERPT_CHARS = 2000
_MAX_LABEL_CHARS = 60


# The label itself is a few words, but the current Claude and GPT models
# reason before answering and that counts against this limit - a 20-token
# cap (as this once was) can leave nothing for the label and quietly turn
# every book "Uncategorized". Only tokens actually generated are billed.
_MAX_OUTPUT_TOKENS = 2048


def _call_anthropic(prompt: str, model: str, api_key: str) -> str:
    client = Anthropic(api_key=api_key)
    response = client.messages.create(
        model=model, max_tokens=_MAX_OUTPUT_TOKENS, messages=[{"role": "user", "content": prompt}])
    return "".join(b.text for b in response.content if b.type == "text")


def _call_openai(prompt: str, model: str, api_key: str) -> str:
    client = OpenAI(api_key=api_key)
    response = client.chat.completions.create(
        # max_completion_tokens: OpenAI's reasoning models reject max_tokens.
        model=model, max_completion_tokens=_MAX_OUTPUT_TOKENS,
        messages=[{"role": "user", "content": prompt}])
    return response.choices[0].message.content


def _call_xai(prompt: str, model: str, api_key: str) -> str:
    return responses_api.text("xai", model, api_key, prompt, max_output_tokens=_MAX_OUTPUT_TOKENS)


_CALLERS = {"anthropic": _call_anthropic, "openai": _call_openai, "xai": _call_xai}


def suggest_category(text: str, provider: str = None, model: str = None,
                      api_key: str = None) -> str | None:
    """Returns a short label, or None if suggestion isn't possible/failed -
    the caller should default to "Uncategorized" in that case."""
    excerpt = _IMAGE_MARKDOWN_RE.sub("", text or "").strip()[:_MAX_EXCERPT_CHARS]
    if not excerpt:
        return None

    provider = (provider or os.environ.get("LLM_PROVIDER") or DEFAULT_PROVIDER).lower()
    if provider not in _CALLERS:
        return None
    model = model or DEFAULT_MODEL_BY_PROVIDER[provider]

    resolved_key = api_key or os.environ.get(_API_KEY_ENV_VAR[provider])
    if not resolved_key:
        return None

    prompt = PROMPT_TEMPLATE.format(excerpt=excerpt)
    try:
        label = _CALLERS[provider](prompt, model, resolved_key)
    except Exception:
        return None

    label = (label or "").strip().strip('"').strip("'").strip()
    return label[:_MAX_LABEL_CHARS] if label else None
