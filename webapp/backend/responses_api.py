"""
The Responses API as OpenAI and xAI both serve it - shared by the features
here that call it: QnA's structured transcription with GPT or Grok, and
Grok's text answers for categories and Data Generation. (Scanned pages go
through pipeline/vision_ocr.py, which has its own copy of the xAI call, so
the pipeline keeps working on its own.)

xAI's API takes the official OpenAI SDK pointed at its own address, as
xAI's docs show. Every call here is made with store=False: by default a
Responses API answer is kept by the provider (xAI: "New responses will be
stored for 30 days and then permanently deleted"), and the pages read here
can be someone's private writing. Checked against docs.x.ai and
developers.openai.com on 3 Dec 2026.
"""
import os

from openai import OpenAI

from .models import API_KEY_ENV_VAR, PROVIDER_NAME

XAI_BASE_URL = "https://api.x.ai/v1"  # same as pipeline/vision_ocr.py


def client(provider: str, api_key: str | None) -> OpenAI:
    """An SDK client for `provider` ("openai" or "xai"). Without a
    browser-supplied key it uses the provider's own environment variable -
    the OpenAI SDK would otherwise send OPENAI_API_KEY to xAI."""
    key = api_key or os.environ.get(API_KEY_ENV_VAR[provider])
    if not key:
        raise RuntimeError(f"{API_KEY_ENV_VAR[provider]} is not set - add your {PROVIDER_NAME[provider]} "
                           "API key in the API Keys panel.")
    if provider == "xai":
        return OpenAI(api_key=key, base_url=XAI_BASE_URL)
    return OpenAI(api_key=key)


def image(base64_jpeg: str) -> dict:
    """A JPEG as a Responses API image input."""
    return {"type": "input_image", "detail": "high", "image_url": f"data:image/jpeg;base64,{base64_jpeg}"}


def check_finished(response, model: str, what: str = "this") -> None:
    """Raises RuntimeError for an answer that didn't finish: declined (a
    "refusal" output item, or stopped by a content filter) or cut off at the
    output limit (status "incomplete")."""
    for item in getattr(response, "output", None) or []:
        for part in getattr(item, "content", None) or []:
            if getattr(part, "type", None) == "refusal":
                reason = getattr(part, "refusal", "") or ""
                raise RuntimeError(f"{model} declined {what}" + (f": {reason}" if reason else "."))
    if getattr(response, "status", None) == "incomplete":
        details = getattr(response, "incomplete_details", None)
        if getattr(details, "reason", None) == "content_filter":
            raise RuntimeError(f"{model} declined {what} (a content filter).")
        raise RuntimeError(f"{model}'s answer was cut off at the output limit before it was complete - "
                           "try again, or pick a different model.")


def text(provider: str, model: str, api_key: str | None, user_text: str,
         instructions: str | None = None, max_output_tokens: int = 16000) -> str:
    """One text answer. `instructions` is the system prompt. The input goes
    as a message list - the form xAI's docs show (a bare string is OpenAI's)."""
    request = dict(model=model, input=[{"role": "user", "content": user_text}],
                   max_output_tokens=max_output_tokens, store=False)
    if instructions:
        request["instructions"] = instructions
    response = client(provider, api_key).responses.create(**request)
    check_finished(response, model, "the request")
    return response.output_text or ""
