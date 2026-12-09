"""
Stage 2 (alternative engine): vision-LLM based extraction for scanned pages.

Why this exists alongside ocr.py: classical CV (Tesseract + geometry
heuristics) works well and costs almost nothing when a document is clean
printed text on a plain background. It struggles when a document mixes
dense non-Latin text with photos/halftone textures on the same page -
telling "paragraph" from "photo" by pixel statistics alone gets genuinely
unreliable, as shown in testing on a real scanned book. A vision-language
model doesn't have that problem: it understands the page semantically
rather than measuring stroke widths, so it can correctly separate text from
photos from handwriting even on messy real-world scans, and it reads
non-Latin scripts far more robustly than a small local OCR model.

The trade-off is explicit and real: this calls a cloud model per page,
which costs tokens and real energy, undoing the "minimal footprint" framing
of the classical pipeline. Use this deliberately, for documents where
ocr.py's output quality isn't good enough - not as the default for every
PDF. A sensible policy: try the classical pipeline first (main.py), and
only fall back to this one for pages/documents where it clearly fails.

Three providers, same prompt/output contract - pick whichever API key you
actually have:
  - "anthropic" (default): claude-opus-5-5; claude-fable-5-2 for the very
    hardest pages, claude-sonnet-5-5 / claude-haiku-5-5 for cheaper, faster
    runs on clean print. Needs ANTHROPIC_API_KEY.
  - "openai": gpt-6.2-sol; gpt-6.2-astra (most capable), gpt-6.1-terra,
    gpt-6-luna (cheapest). Needs OPENAI_API_KEY.
  - "xai": grok-4.7; grok-4.3 (cheaper). Needs XAI_API_KEY.
(The webapp's model picker lists these with prices - webapp/backend/models.py.)
None of the keys is the same thing as a claude.ai, ChatGPT or Grok
subscription - all are separate, billed-by-usage API credentials from each
provider's own developer console.

The current models of all three providers reason before they answer; for
Anthropic and OpenAI that reasoning counts against the output-token limit
(xAI's limit covers only the visible answer) - hence the generous
_MAX_OUTPUT_TOKENS below (only tokens actually generated are billed).
"""
import base64
import json
import os
import re

from anthropic import Anthropic
from openai import OpenAI

DEFAULT_PROVIDER = "anthropic"

DEFAULT_MODEL_BY_PROVIDER = {
    # Kept in step with webapp/backend/models.py, the catalog the app's model
    # picker shows (with the cheaper/stronger alternatives and prices).
    "anthropic": "claude-opus-5-5",
    "openai": "gpt-6.2-sol",
    "xai": "grok-4.7",
}

# Reasoning tokens count against this limit on the current models of both
# providers, on top of a dense page's JSON - 4096 could cut a page off
# mid-answer. Only tokens actually generated are billed. (Anthropic's SDK
# accepts this without streaming.)
_MAX_OUTPUT_TOKENS = 16000

# Claude models that accept the server-side refusal fallback: a page a
# safety classifier declines by mistake is re-run on another model instead
# of failing. Claude Haiku 5.5 has no server-side fallback, and older models
# predate the parameter, so they're called without it.
_ANTHROPIC_FALLBACK_MODELS = frozenset({
    "claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5",
})

PROMPT = """You are digitising a scanned book/document page for a Word document.

Return ONLY a JSON object (no markdown fences, no commentary) shaped like:
{
  "blocks": [
    {"type": "text", "language": "th", "text": "...", "bbox": [x0, y0, x1, y1], "confidence": 95, "unsure": []},
    {"type": "photo", "bbox": [x0, y0, x1, y1]},
    {"type": "handwriting", "text": "best-effort transcription, or null if illegible", "bbox": [x0, y0, x1, y1], "confidence": 60, "unsure": ["..."]}
  ]
}

Rules:
- List blocks in natural top-to-bottom reading order.
- "bbox" is [left, top, right, bottom] as FRACTIONS of the image width/height (0.0-1.0), tightly
  cropping just that block.
- "type": "text" for any printed/typed text, ONE BLOCK PER PARAGRAPH: keep the page's own paragraph
  structure exactly. A new paragraph starts where a line is indented, after a visible gap between
  lines, or after a heading. Never put two paragraphs into one block, and never split one paragraph
  into several blocks. A heading or title, a page number, a running header and a footer are each a
  block of their own.
  "photo" for photographs, illustrations, decorative graphics - do not attempt to transcribe these,
  just give an accurate bbox. "handwriting" for handwritten notes/annotations - attempt a real
  transcription; if genuinely illegible, set "text" to null rather than guessing.
- Inside a block, keep the page's own lines: put a line break ("\\n") exactly where each printed
  line ends, so line N of "text" is line N of that block on the page - a reviewer checks the two side
  by side, line by line. Don't join wrapped lines and don't break a line where the page doesn't. A
  hyphen printed at the end of a line stays there. Where a line ends between two phrases or
  sentences - where the text would have a space if the line hadn't broken there (Thai puts a space
  between phrases, which the end of a line hides) - end that line with one space before the "\\n";
  where the line breaks inside a phrase or a word, put no space there.
- Keep punctuation exactly as printed: every full stop, comma, colon, quotation mark (curly “ ” stay
  curly), bracket, dash, ellipsis, Thai mark (ๆ ฯ ฯลฯ) and space, where the page has it - add none,
  drop none, change none.
- "language" (text blocks only): best-guess language code (e.g. "th", "en"). If a block mixes
  languages, pick the dominant one.
- "confidence" (text and handwriting blocks only, omit for photo): your own honest 0-100 estimate
  of how certain you are the transcription is fully correct. 100 = certain and unambiguous, lower
  for unclear handwriting, damaged/blurry print, or guessed characters. Be genuinely self-critical -
  this drives a human-review flag downstream, so an overconfident score defeats its purpose.
- "unsure" (text and handwriting blocks): every piece of "text" you are not certain you read
  correctly - an unclear character, a guessed word, a smudged number - each copied exactly,
  character for character, from "text", together with a neighbouring word or two so it is unique on
  the page. [] if you are certain of every character. A reviewer checks exactly these spots against
  the scan, so list every guess.
- Transcribe text exactly as written, including any errors in the original - don't correct or
  modernise spelling.
- Do not skip page numbers, headers, or footers - include them as their own text blocks.
"""


def _encode_image(png_bytes: bytes) -> str:
    return base64.b64encode(png_bytes).decode("ascii")


def _strip_code_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return text


# JSON escape characters that json.loads accepts after a backslash - anything
# else is a decode error, e.g. json.decoder.JSONDecodeError: Invalid \escape.
_VALID_JSON_ESCAPE_CHARS = '"\\/bfnrtu'
_INVALID_ESCAPE_RE = re.compile(r'\\(?![' + re.escape(_VALID_JSON_ESCAPE_CHARS) + '])')


def _repair_invalid_escapes(text: str) -> str:
    """Vision-LLM responses occasionally contain a literal backslash that
    isn't part of a valid JSON escape sequence - most often inside
    transcribed text that itself contains one (a fraction, a file path, a
    stray OCR artifact), which json.loads rejects outright rather than
    treating as a literal character the way a human reader would. Doubles
    any such backslash so it parses as a literal '\\', without touching
    already-valid escapes like \\n or \\"."""
    return _INVALID_ESCAPE_RE.sub(r"\\\\", text)


# Characters that legitimately follow the closing quote of a JSON string
# value (ignoring whitespace) - a comma or closing bracket/brace, or a
# colon for a key string. Anything else means the quote we just saw wasn't
# really closing the string.
_STRING_END_FOLLOWERS = set(",}]:")


def _repair_unescaped_quotes(text: str) -> str:
    """Vision-LLM responses occasionally transcribe text containing a
    literal double quote (a quoted phrase, a unit mark, an OCR artifact)
    without escaping it - json.loads reads that quote as ending the string
    early, then chokes on whatever real JSON follows with a misleading
    "Expecting ',' delimiter" error nowhere near the actual mistake.

    A real JSON parser can't be reimplemented here just to fix this, so
    this walks the text once tracking whether it's inside a string, and
    for every quote encountered there, peeks at what follows: a real
    string-ending quote is always immediately followed (after whitespace)
    by a delimiter (',', '}', ']', or ':' for a key) - anything else means
    this quote is page content, not JSON syntax, so it's escaped in place
    and the string is treated as still open. This is a heuristic, not a
    real parser: a content quote that happens to be followed by one of
    those delimiter characters (e.g. a quoted word right before a comma)
    will still be misread as closing the string - same "best-effort, not
    bulletproof" tradeoff _repair_invalid_escapes above already accepts."""
    result = []
    in_string = False
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if in_string and ch == "\\" and i + 1 < n:
            result.append(ch)
            result.append(text[i + 1])
            i += 2
            continue
        if ch == '"':
            if in_string:
                j = i + 1
                while j < n and text[j] in " \t\r\n":
                    j += 1
                if j >= n or text[j] in _STRING_END_FOLLOWERS:
                    in_string = False
                    result.append(ch)
                else:
                    result.append('\\"')
            else:
                in_string = True
                result.append(ch)
            i += 1
            continue
        result.append(ch)
        i += 1
    return "".join(result)


def _error_context(text: str, error: json.JSONDecodeError, window: int = 150) -> str:
    """A window of `text` centered on where `error` actually occurred,
    rather than always the start of the response - a response can run to
    thousands of characters of transcribed page text, and the mistake is
    routinely nowhere near the beginning (as a fixed "first 300 chars"
    snippet used to show)."""
    start = max(0, error.pos - window)
    end = min(len(text), error.pos + window)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(text) else ""
    return f"{prefix}{text[start:end]}{suffix}"


def _parse_model_json(raw: str) -> dict:
    cleaned = _strip_code_fences(raw)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as e:
        # `e` itself is deleted the moment this except block ends (normal
        # Python behavior for `except ... as name`), so it's saved under a
        # different name to report on below, after the repairs are tried.
        original_error = e

    for repaired in (
        _repair_invalid_escapes(cleaned),
        _repair_unescaped_quotes(cleaned),
        _repair_unescaped_quotes(_repair_invalid_escapes(cleaned)),
    ):
        try:
            return json.loads(repaired)
        except json.JSONDecodeError:
            continue  # a repair attempt can itself produce different (or worse) invalid
                      # JSON - the diagnostic below always reports on the original,
                      # unrepaired response, which is what a human debugging this needs
                      # to see, not wherever a failed repair attempt happened to break.

    raise ValueError(
        f"Vision-LLM response wasn't valid JSON even after escape/quote repair ({original_error}). "
        f"Text near the error: {_error_context(cleaned, original_error)!r}"
    ) from original_error


_API_KEY_ENV_VAR = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "xai": "XAI_API_KEY"}
_PROVIDER_DISPLAY_NAME = {"anthropic": "Anthropic", "openai": "OpenAI", "xai": "xAI"}


def _cut_off_error(model: str) -> RuntimeError:
    return RuntimeError(
        f"{model}'s answer for this page was cut off at the output limit before the transcription "
        "was complete - retry the page, or pick a different model for it.")


def _call_anthropic(png_bytes: bytes, model: str, api_key: str) -> str:
    client = Anthropic(api_key=api_key)
    request = dict(
        model=model,
        max_tokens=_MAX_OUTPUT_TOKENS,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {
                    "type": "base64", "media_type": "image/png",
                    "data": _encode_image(png_bytes),
                }},
                {"type": "text", "text": PROMPT},
            ],
        }],
    )
    if model in _ANTHROPIC_FALLBACK_MODELS:
        response = client.beta.messages.create(
            **request, betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    else:
        response = client.messages.create(**request)
    stop_reason = getattr(response, "stop_reason", None)
    if stop_reason == "refusal":
        raise RuntimeError(f"{model} declined to transcribe this page (a safety filter) - "
                           "retry it, or pick a different model for it.")
    if stop_reason == "max_tokens":
        raise _cut_off_error(model)
    # Only the text blocks: the current models put a (usually empty)
    # thinking block in front of the answer.
    return "".join(b.text for b in response.content if b.type == "text")


def _call_openai(png_bytes: bytes, model: str, api_key: str) -> str:
    client = OpenAI(api_key=api_key)
    response = client.chat.completions.create(
        model=model,
        # max_completion_tokens, not max_tokens: OpenAI's reasoning models -
        # every current one - reject max_tokens, and their reasoning counts
        # against this budget. Older models accept it too.
        max_completion_tokens=_MAX_OUTPUT_TOKENS,
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": PROMPT},
                {"type": "image_url", "image_url": {
                    "url": f"data:image/png;base64,{_encode_image(png_bytes)}",
                }},
            ],
        }],
    )
    choice = response.choices[0]
    refusal = getattr(choice.message, "refusal", None)
    if refusal:
        raise RuntimeError(f"{model} declined to transcribe this page: {refusal}")
    if getattr(choice, "finish_reason", None) == "length":
        raise _cut_off_error(model)
    return choice.message.content or ""


# xAI's API takes the OpenAI SDK pointed at its own address, as xAI's docs
# show. Pages go through its Responses API, where xAI documents image input,
# with store=False: by default xAI keeps every response for 30 days ("New
# responses will be stored for 30 days and then permanently deleted"), and a
# scanned page can be someone's private writing. (docs.x.ai, 3 Dec 2026.)
XAI_BASE_URL = "https://api.x.ai/v1"


def responses_output_text(response, model: str) -> str:
    """The answer text of a Responses API call (xAI's, or OpenAI's), or a
    clear error for one that didn't finish: declined (a "refusal" output
    item, or stopped by a content filter) or cut off before the end."""
    for item in getattr(response, "output", None) or []:
        for part in getattr(item, "content", None) or []:
            if getattr(part, "type", None) == "refusal":
                reason = getattr(part, "refusal", "") or ""
                raise RuntimeError(f"{model} declined to transcribe this page" +
                                   (f": {reason}" if reason else " - retry it, or pick a different model for it."))
    if getattr(response, "status", None) == "incomplete":
        details = getattr(response, "incomplete_details", None)
        if getattr(details, "reason", None) == "content_filter":
            raise RuntimeError(f"{model} declined to transcribe this page (a content filter) - "
                               "retry it, or pick a different model for it.")
        raise _cut_off_error(model)
    return response.output_text or ""


def _call_xai(png_bytes: bytes, model: str, api_key: str) -> str:
    client = OpenAI(api_key=api_key, base_url=XAI_BASE_URL)
    response = client.responses.create(
        model=model,
        # Counts only the visible answer on xAI (its reasoning is extra).
        max_output_tokens=_MAX_OUTPUT_TOKENS,
        store=False,
        input=[{
            "role": "user",
            "content": [
                {"type": "input_image", "detail": "high",
                 "image_url": f"data:image/png;base64,{_encode_image(png_bytes)}"},
                {"type": "input_text", "text": PROMPT},
            ],
        }],
    )
    return responses_output_text(response, model)


def supports_logprobs(model: str | None) -> bool:
    """Whether `model` can return per-token log-probabilities (see
    extract_page_with_vision_logprobs). Only OpenAI's older non-reasoning
    GPT-4o / GPT-4.1 family can - OpenAI shuts those down on 14 Jan 2027 -
    while its reasoning models, every current one included, don't return
    them, so asking would only fail."""
    return (model or DEFAULT_MODEL_BY_PROVIDER["openai"]).lower().startswith(("gpt-4o", "gpt-4.1"))


_CALLERS = {"anthropic": _call_anthropic, "openai": _call_openai, "xai": _call_xai}


def extract_page_with_vision(png_bytes: bytes, model: str = None, api_key: str = None,
                              provider: str = None) -> list[dict]:
    """Sends one rendered page image to a vision-LLM and returns a list of
    blocks, each with pixel-space bbox coordinates already converted from
    the model's normalized (0-1) output. `provider` picks which API this
    calls ("anthropic", "openai" or "xai", default "anthropic" or
    $VISION_LLM_PROVIDER); `model` defaults to that provider's flagship
    model if omitted."""
    provider = (provider or os.environ.get("VISION_LLM_PROVIDER") or DEFAULT_PROVIDER).lower()
    if provider not in _CALLERS:
        raise ValueError(f"Unknown vision LLM provider {provider!r} - expected 'anthropic', 'openai' or 'xai'")
    model = model or DEFAULT_MODEL_BY_PROVIDER[provider]

    env_var = _API_KEY_ENV_VAR[provider]
    resolved_key = api_key or os.environ.get(env_var)
    if not resolved_key:
        raise RuntimeError(
            f"{env_var} is not set. The vision-LLM OCR engine needs your own "
            f"{_PROVIDER_DISPLAY_NAME[provider]} API key - this is not the same as a claude.ai "
            f"or ChatGPT Plus subscription."
        )

    raw = _CALLERS[provider](png_bytes, model, resolved_key)
    parsed = _parse_model_json(raw)
    return _blocks_with_pixel_bboxes(parsed, png_bytes)


def _blocks_with_pixel_bboxes(parsed: dict, png_bytes: bytes) -> list[dict]:
    """Converts each block's normalized (0-1) bbox to real pixel coordinates
    - shared by extract_page_with_vision above and
    extract_page_with_vision_logprobs below."""
    from PIL import Image
    import io
    img = Image.open(io.BytesIO(png_bytes))
    w, h = img.size

    blocks = []
    for b in parsed.get("blocks", []):
        x0, y0, x1, y1 = b["bbox"]
        blocks.append({
            **b,
            "bbox_px": (int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)),
        })
    return blocks


def extract_page_with_vision_logprobs(png_bytes: bytes, model: str = None,
                                       api_key: str = None) -> tuple[list[dict], str, list[tuple[str, float]]]:
    """OpenAI's GPT-4o / GPT-4.1 family only (see supports_logprobs - callers
    check it first): same page-to-blocks extraction as
    extract_page_with_vision, but additionally requests per-token log-
    probabilities on the completion, for callers that want to flag spans
    the model was statistically unsure about - a signal orthogonal to (and
    less gameable than) its own self-reported confidence number, since a
    raw next-token probability isn't something the model can simply
    overstate the way a free-text self-assessment can. The Anthropic
    Messages API doesn't currently expose per-token logprobs, so there is
    no equivalent for that provider - callers check which provider handled
    a page before calling this (see review.py's _openai_logprob_flags).

    Returns (blocks, raw_completion_text, token_logprobs) where
    token_logprobs is [(token_string, logprob), ...] in completion order -
    concatenating every token_string reconstructs raw_completion_text
    exactly, which is what lets a caller map a token span back to a
    character range in it."""
    model = model or DEFAULT_MODEL_BY_PROVIDER["openai"]
    resolved_key = api_key or os.environ.get(_API_KEY_ENV_VAR["openai"])
    if not resolved_key:
        raise RuntimeError(
            f"{_API_KEY_ENV_VAR['openai']} is not set. The vision-LLM OCR engine needs your own "
            f"{_PROVIDER_DISPLAY_NAME['openai']} API key - this is not the same as a claude.ai "
            f"or ChatGPT Plus subscription."
        )

    client = OpenAI(api_key=resolved_key)
    response = client.chat.completions.create(
        model=model,
        max_completion_tokens=_MAX_OUTPUT_TOKENS,
        logprobs=True,
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": PROMPT},
                {"type": "image_url", "image_url": {
                    "url": f"data:image/png;base64,{_encode_image(png_bytes)}",
                }},
            ],
        }],
    )
    raw = response.choices[0].message.content
    choice_logprobs = response.choices[0].logprobs
    token_logprobs = (
        [(item.token, item.logprob) for item in choice_logprobs.content]
        if choice_logprobs and choice_logprobs.content else []
    )

    parsed = _parse_model_json(raw)
    blocks = _blocks_with_pixel_bboxes(parsed, png_bytes)
    return blocks, raw, token_logprobs
