"""
The one place the webapp's provider/model choices live. Every feature that
calls a text or vision model (vision OCR, categorisation, content
generation, the review cross-checks) used to carry its own copy of the
same two default model ids - and the frontend could only pick a provider,
never the model. The catalog below feeds the "Model" picker in the Data
Store tab (GET /api/models) and the per-feature defaults.

The ids are what the providers' APIs accept as of CATALOG_CHECKED. Models
move fast (this list once offered GPT-4o after OpenAI had scheduled its
shutdown), so re-check it against each provider's models page from time to
time. A newer model that isn't listed yet can still be typed into the
picker's "Custom model id" field - the backend passes any id through
unchanged.
"""

PROVIDERS = [
    {"id": "anthropic", "label": "Claude (Anthropic)"},
    {"id": "openai", "label": "GPT (OpenAI)"},
    {"id": "xai", "label": "Grok (xAI)"},
]

# The environment variable each provider's server-side key is read from, when
# a browser doesn't send one.
API_KEY_ENV_VAR = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "xai": "XAI_API_KEY"}
PROVIDER_NAME = {"anthropic": "Anthropic", "openai": "OpenAI", "xai": "xAI"}

# First entry per provider is that provider's default. `label` is what the
# dropdown shows (kept short so the picker fits beside its label);
# `description` is the one-line "when to pick this" hint shown under it.
# `handwriting: True` marks the models to use for handwritten pages - each
# provider's recommended and most capable one. Picking any other model shows
# a note naming these (the Data Store form): on 3 Dec 2026, GPT-6 Luna read
# none of a test page's handwritten Thai slips (it kept only their pictures)
# while GPT-6.2 Sol read them all.
#
# Checked against the providers' own model pages on CATALOG_CHECKED (prices
# are USD per million input / output tokens). Every entry takes image input.
# Not listed on purpose: GPT-4o and GPT-4.1 (OpenAI shuts both down on
# 14 Jan 2027) and anything else with an announced shutdown date.
CATALOG_CHECKED = "2026-11-28"
MODELS = {
    "anthropic": [
        {"id": "claude-opus-5-5", "label": "Claude Opus 5.5 (recommended)", "handwriting": True,
         "description": "Very accurate on messy, faded or handwritten pages - $4 / $20."},
        {"id": "claude-fable-5-2", "label": "Claude Fable 5.2 (most capable)", "handwriting": True,
         "description": "Anthropic's most capable model, for the hardest pages - slower, $8 / $40."},
        {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5 (faster)",
         "description": "Faster, at half Opus's price - good on clean printed pages. $2 / $10."},
        {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5 (cheapest)",
         "description": "Fastest and cheapest - fine for clean, simple printed pages. $0.10 / $0.50."},
    ],
    "openai": [
        {"id": "gpt-6.2-sol", "label": "GPT-6.2 Sol (recommended)", "handwriting": True,
         "description": "OpenAI's balanced flagship - accuracy and cost for everyday work. $2 / $10."},
        {"id": "gpt-6.2-astra", "label": "GPT-6.2 Astra (most capable)", "handwriting": True,
         "description": "OpenAI's most capable model, for the hardest pages - $8 / $40."},
        {"id": "gpt-6.1-terra", "label": "GPT-6.1 Terra (fast)",
         "description": "Fast and efficient, built for visual work - $1 / $5."},
        {"id": "gpt-6-luna", "label": "GPT-6 Luna (cheapest)",
         "description": "OpenAI's most efficient model, for high-volume work - $0.10 / $0.50."},
    ],
    # docs.x.ai (now docs.grok.com), checked 3 Dec 2026: both take images
    # and structured output. Older 4.6 / 4.5 / 4.20 releases aren't listed -
    # 4.6 and 4.5 cost the same as 4.7. Prices double for a prompt of
    # 200k+ tokens, far beyond a page.
    "xai": [
        {"id": "grok-4.7", "label": "Grok 4.7 (recommended)", "handwriting": True,
         "description": "xAI's most capable model - $2 / $6."},
        {"id": "grok-4.3", "label": "Grok 4.3 (cheaper)",
         "description": "Cheaper and quicker, for clean printed pages - $1.25 / $2.50."},
    ],
}

# Claude models that accept the server-side refusal fallback (a page a
# safety classifier declines by mistake is re-run on another model). Claude
# Haiku 5.5 has none, and older models predate it. The pipeline's own copy
# is pipeline/vision_ocr.py's _ANTHROPIC_FALLBACK_MODELS.
CLAUDE_FALLBACK_MODELS = frozenset({
    "claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5",
})

DEFAULT_PROVIDER = "anthropic"
DEFAULT_MODEL_BY_PROVIDER = {provider: entries[0]["id"] for provider, entries in MODELS.items()}

# Model families whose provider has announced a shutdown (OpenAI's
# deprecations page, checked CATALOG_CHECKED): GPT-4o / GPT-4.1 and their
# minis on 14 Jan 2027; GPT-5 (+ mini/nano/pro) and o3 (+ pro) on
# 11 Dec 2026; GPT-5.1, GPT-5.3 Codex and GPT-5.4 nano on 1 Apr 2027.
# An entry covers the bare id and its dated/sized variants ("gpt-4o" ->
# "gpt-4o-mini", "gpt-4o-2024-11-20") but not a different version
# ("gpt-5" doesn't cover "gpt-5.4"). The picker drops a remembered choice
# from this list instead of quietly sticking with a model about to go.
RETIRING = ["gpt-4o", "gpt-4.1", "gpt-5", "gpt-5.1", "gpt-5.3-codex", "gpt-5.4-nano", "o3"]


def is_retiring(model_id: str | None) -> bool:
    model_id = (model_id or "").strip().lower()
    return any(model_id == family or model_id.startswith(family + "-") for family in RETIRING)


def catalog() -> dict:
    """What the frontend's model picker renders - see GET /api/models.
    `checked` dates the list, so its age is visible in the picker."""
    return {"providers": PROVIDERS, "models": MODELS, "defaults": DEFAULT_MODEL_BY_PROVIDER,
            "checked": CATALOG_CHECKED, "retiring": RETIRING}


def normalize_model(model: str | None) -> str | None:
    """A model id as typed into the picker: whitespace trimmed, empty -> None
    (meaning "the provider's default")."""
    model = (model or "").strip()
    return model or None


def display_name(provider: str | None, model_id: str | None) -> str:
    """A model's short name - "Grok 4.7" for the entry labelled "Grok 4.7
    (recommended)" - or the id itself for one the catalog doesn't list."""
    for entry in MODELS.get(provider or "", []):
        if entry["id"] == model_id:
            return entry["label"].split(" (")[0]
    return model_id or ""
