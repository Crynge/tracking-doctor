"""Optional bring-your-own-key AI layer: findings in, fix ticket out.

The core audit never needs this module, an API key, or a network connection.
It runs only when the user passes ``--explain`` *and* has configured their
own key (or a local Ollama server). No key means a one-line skip, never an
error, and the report is already complete without it.

Privacy is the whole design constraint here. A HAR can contain cookies,
tokens, and customer data, so this layer is deliberately unable to see one:
it receives only the findings and aggregate counts, and even those are
scrubbed first — URLs and query strings removed, email/phone patterns
redacted, event/transaction ids withheld, and the offending value in a
``pii-in-params`` finding dropped entirely. Raw payloads, request headers,
parameters, file names, and timestamps are never sent. What does go: rule
names, severities, sanitised finding messages (which can include event
names and purchase values/currencies), the suggested fixes, and counts.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlparse

from .models import Event, Finding
from .rules import health_score, redact

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_OLLAMA_MODEL = "llama3.1"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

SKIP_LINE = ("AI fix ticket skipped: no API key set — set "
             "TRACKING_DOCTOR_LLM_API_KEY, or point TRACKING_DOCTOR_LLM_BASE_URL "
             "at a local Ollama server. The report above is complete without it.")

_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_QUERY_RE = re.compile(r"\?[^\s'\"]+")
_HASH_ID_RE = re.compile(r"#[A-Za-z0-9][A-Za-z0-9._-]*")
_QUOTED_ID_RE = re.compile(
    r"((?:transaction/event|transaction|event) id )(['\"])[^'\"]+\2", re.IGNORECASE)
_SECRET_KV_RE = re.compile(
    r"\b(token|secret|password|passwd|authorization|cookie|api[_-]?key|session|auth)"
    r"\s*[:=]\s*\S+", re.IGNORECASE)
_PARAM_RE = re.compile(r"Parameter '([^']{1,64})'")


@dataclass(frozen=True)
class Explanation:
    text: str
    generated: bool  # False for the one-line skip / failure note


@dataclass(frozen=True)
class LLMConfig:
    api_key: str | None
    base_url: str
    model: str


def config_from_env(environ: dict | None = None) -> LLMConfig | None:
    """The user's own key/endpoint, or None if they configured neither.

    A local base URL (Ollama's OpenAI-compatible endpoint, typically
    http://localhost:11434/v1) needs no key at all — and an OPENAI_API_KEY
    that happens to be in the environment is not sent to it.
    """
    env = os.environ if environ is None else environ
    explicit_base = (env.get("TRACKING_DOCTOR_LLM_BASE_URL") or "").strip()
    base_url = (explicit_base or DEFAULT_BASE_URL).rstrip("/")
    is_local = urlparse(base_url).hostname in LOCAL_HOSTS
    key = (env.get("TRACKING_DOCTOR_LLM_API_KEY") or "").strip() or None
    if key is None and not is_local:
        key = (env.get("OPENAI_API_KEY") or "").strip() or None
    if key is None and not (explicit_base and is_local):
        return None
    model = (env.get("TRACKING_DOCTOR_LLM_MODEL") or "").strip() or (
        DEFAULT_OLLAMA_MODEL if is_local else DEFAULT_MODEL)
    return LLMConfig(api_key=key, base_url=base_url, model=model)


def sanitize_text(text: str) -> str:
    """Strip anything that could identify a session, order, or person."""
    text = redact(str(text))                       # emails, phones
    text = _URL_RE.sub("[url withheld]", text)     # whole URL, query and all
    text = _QUERY_RE.sub("?[query withheld]", text)
    text = _SECRET_KV_RE.sub(r"\1=[withheld]", text)
    text = _QUOTED_ID_RE.sub(r"\1[id withheld]", text)
    text = _HASH_ID_RE.sub("#[id withheld]", text)
    return text


def _finding_summary(f: Finding) -> dict:
    if f.rule == "pii-in-params":
        # The message quotes the offending value; keep only the param name.
        m = _PARAM_RE.search(f.message)
        name = sanitize_text(m.group(1)) if m else "unknown"
        message = (f"Parameter {name!r} appears to contain personal data "
                   "(value withheld).")
    else:
        message = sanitize_text(f.message)
    # f.event is omitted on purpose: the label carries the event/order id.
    return {"rule": f.rule, "severity": f.severity,
            "message": message, "suggested_fix": sanitize_text(f.fix)}


def build_summary(events: list[Event], findings: list[Finding]) -> dict:
    """Everything the AI layer is allowed to know. Counts + findings only."""
    counts = Counter(f.severity for f in findings)
    return {
        "event_count": len(events),
        "events_by_platform_source": dict(sorted(
            Counter(f"{e.platform}/{e.source}" for e in events).items())),
        "health_score": health_score(findings),
        "finding_counts": {k: counts[k] for k in ("error", "warning", "info")},
        "findings": [_finding_summary(f) for f in findings],
    }


_SYSTEM = (
    "You turn GA4 / Meta Pixel+CAPI tracking-audit findings into one "
    "developer-ready fix ticket in Markdown: a title, a two-sentence summary, "
    "the fixes in priority order grouped by root cause (a missing event_id and "
    "an unpaired browser/server event are usually one bug), and acceptance "
    "criteria with concrete verification steps (GA4 DebugView, Meta Test "
    "Events, re-running the audit). Use only the findings given — invent no "
    "new problems, ids, URLs, or numbers. Ids were withheld for privacy; tell "
    "the developer to take them from the local report. Consent-signal absence "
    "is best-effort and can be legitimate, and server-only events are often ad "
    "blockers — flag those as verify-first, not definite bugs."
)


def _urllib_transport(url: str, headers: dict, payload: dict, timeout: float) -> dict:
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def explain_findings(events: list[Event], findings: list[Finding],
                     environ: dict | None = None, transport=None,
                     timeout: float = 60.0) -> Explanation:
    """Draft a fix ticket with the user's own LLM, or explain the skip in one line.

    Never raises for a missing key or a failed call: the audit result and its
    exit code must not depend on an optional extra.
    """
    config = config_from_env(environ)
    if config is None:
        return Explanation(SKIP_LINE, generated=False)
    headers = {"Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    payload = {
        "model": config.model,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": "Sanitised audit findings:\n"
             + json.dumps(build_summary(events, findings), indent=2)},
        ],
    }
    try:
        data = (transport or _urllib_transport)(
            f"{config.base_url}/chat/completions", headers, payload, timeout)
        text = data["choices"][0]["message"]["content"].strip()
        if not text:
            raise ValueError("empty response")
    except Exception as exc:  # network, HTTP, malformed reply — all non-fatal
        return Explanation(
            f"AI fix ticket skipped: the LLM call failed ({type(exc).__name__}). "
            "The report above is complete without it.", generated=False)
    return Explanation(text, generated=True)
