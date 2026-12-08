"""
Masks API keys in text the server keeps or prints - its logs, a job's log
the browser polls, an error it hands back.

Keys come from each person's browser with every request and are never saved
here (see accounts.py), but a provider's error can quote part of one
("Incorrect API key provided: sk-proj-ab***yz"), and that text then goes to
the console - which Docker keeps - and into a job's log. Everything that
looks like a key is replaced with its first few characters and "…[key hidden]",
enough to tell which key it was without keeping any of the secret part.
"""
import re

# Anthropic (sk-ant-...), OpenAI (sk-..., sk-proj-...) and xAI (xai-...) - with
# any masking a provider has already applied (*, ., …) kept inside the match
# so the whole fragment goes. (Azure Speech's keys are plain hex, like the
# app's own session ids, and Azure doesn't quote them back - left alone.)
_KEY_PATTERNS = re.compile(r"\b(?:sk-ant-|sk-proj-|sk-|xai-)[A-Za-z0-9_\-*.…]{6,}")


def redact_keys(text) -> str:
    """`text` with every API key in it masked; anything else unchanged."""
    if text is None:
        return ""
    return _KEY_PATTERNS.sub(lambda m: m.group(0)[:6] + "…[key hidden]", str(text))
