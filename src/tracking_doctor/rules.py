"""Diagnostic rules. Each finding carries a severity and a concrete fix.

Confidence levels, honestly: deduplication by event_id + event name, purchase
value/currency, and Meta's 7-day CAPI event_time window are documented platform
behaviour. Consent-signal detection (gcs/gcd) is best-effort — absence can be
legitimate outside consent-mode setups, so it is a warning, never an error.
"""
from __future__ import annotations
import difflib, re
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from .models import Event, Finding

GA4_STANDARD = {"page_view","session_start","first_visit","user_engagement","scroll","click",
 "view_search_results","search","sign_up","login","generate_lead","view_item","view_item_list",
 "select_item","add_to_cart","remove_from_cart","view_cart","begin_checkout","add_shipping_info",
 "add_payment_info","purchase","refund","add_to_wishlist","share","form_start","form_submit","video_start"}
META_STANDARD = {"PageView","ViewContent","Search","AddToCart","AddToWishlist","InitiateCheckout",
 "AddPaymentInfo","Purchase","Lead","CompleteRegistration","Contact","Schedule","Subscribe",
 "StartTrial","SubmitApplication","Donate","FindLocation","CustomizeProduct"}
CONVERSIONS = {"purchase","generate_lead","sign_up","Purchase","Lead","CompleteRegistration","Subscribe"}
PURCHASES = {"purchase","Purchase"}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Phone-like: optional +, 10-15 digits with common separators. Deliberately
# conservative so ids/timestamps (pure digit runs in known fields) stay quiet.
PHONE_RE = re.compile(r"(?:\+\d{1,3}[\s-]?)?(?:\(?\d{3,5}\)?[\s-])\d{3,5}[\s-]\d{3,5}\b")
SKIP_PII_KEYS = {"cid","sid","tid","id","eid","event_id","event_time","timestamp","_p","_s","ts","dl_host"}

def redact(text: str) -> str:
    text = EMAIL_RE.sub("[redacted-email]", str(text))
    return PHONE_RE.sub("[redacted-phone]", text)

def _f(rule, sev, msg, fix, ev=""):
    return Finding(rule, sev, redact(msg), fix, redact(ev))

def run_rules(events: list[Event], now: datetime | None = None) -> list[Finding]:
    now = now or datetime.now(timezone.utc)
    out: list[Finding] = []
    if not events:
        return [_f("no-events","error","No GA4 or Meta events found in the inputs.",
                   "Check the HAR was recorded with the Network tab open (and 'Preserve log' on), or that the JSON matches a documented schema.")]
    for e in events:
        p = e.params
        if e.name in CONVERSIONS and not e.event_id:
            out.append(_f("missing-event-id","error",
                f"{e.name} has no event_id, so browser/server copies cannot be deduplicated.",
                "Generate one unique id per conversion (e.g. the order id or a UUID) and send the SAME event_id from browser and server.", e.label))
        if e.name in PURCHASES:
            if e.value is None:
                out.append(_f("missing-value","error", f"{e.name} has no value.",
                    "Send the order total as a number (GA4: value, Meta: custom_data.value).", e.label))
            elif e.value <= 0:
                out.append(_f("missing-value","warning", f"{e.name} value is {e.value:g}.",
                    "Confirm zero/negative orders are intentional (free orders, test orders).", e.label))
            if not e.currency:
                out.append(_f("missing-currency","error", f"{e.name} has no currency.",
                    "Send an ISO 4217 code (USD, INR, GBP...) alongside value.", e.label))
            elif not re.fullmatch(r"[A-Z]{3}", str(e.currency)):
                out.append(_f("missing-currency","warning", f"Currency {e.currency!r} is not a 3-letter ISO code.",
                    "Use uppercase ISO 4217, e.g. 'INR' not 'Rs' or 'inr '.", e.label))
        if e.platform == "ga4" and e.source == "browser":
            for key, what in (("tid","measurement id (tid)"),("cid","client id (cid)"),("sid","session id (sid)")):
                if not p.get(key):
                    out.append(_f("ga4-missing-ids","error" if key!="sid" else "warning",
                        f"GA4 {e.name} is missing its {what}.",
                        "Check the GA4 config tag fires before events and cookies are not blocked/stripped before the hit.", e.label))
            if not (p.get("gcs") or p.get("gcd")):
                out.append(_f("consent-signals-absent","warning",
                    f"GA4 {e.name} carries no gcs/gcd consent signals (best-effort check).",
                    "If you run Google consent mode / a CMP, verify defaults are set before the tag loads. Outside consent-mode setups this can be legitimate.", e.label))
        if e.platform == "meta" and e.source == "server" and e.timestamp:
            if now - e.timestamp > timedelta(days=7):
                out.append(_f("stale-timestamp","error",
                    f"CAPI {e.name} event_time is {(now-e.timestamp).days} days old; Meta rejects server events older than 7 days.",
                    "Send events in near-real time; backfills older than 7 days will not be accepted.", e.label))
            if e.timestamp - now > timedelta(hours=1):
                out.append(_f("stale-timestamp","warning", f"CAPI {e.name} event_time is in the future.",
                    "Check the server clock / timezone conversion (event_time is Unix seconds, UTC).", e.label))
        # PII in params / URL-ish values
        for k, v in p.items():
            if k in SKIP_PII_KEYS or not isinstance(v, str):
                continue
            if EMAIL_RE.search(v) or PHONE_RE.search(v):
                out.append(_f("pii-in-params","error",
                    f"Parameter {k!r} appears to contain personal data: {v}",
                    "Never send raw email/phone in URLs or event params. Remove it, or hash per the platform's user-data spec where that is explicitly supported.", e.label))
        standard = GA4_STANDARD if e.platform == "ga4" else META_STANDARD
        if e.name not in standard:
            close = difflib.get_close_matches(e.name, sorted(standard), n=1, cutoff=0.72)
            # case-only differences are real bugs on both platforms
            case = [s for s in standard if s.lower() == e.name.lower()]
            suggestion = case[0] if case else (close[0] if close else None)
            if suggestion:
                out.append(_f("event-name-typo","warning",
                    f"Event name {e.name!r} is not standard — did you mean {suggestion!r}?",
                    f"Rename to {suggestion!r} everywhere (browser, server, and any conversions built on it), or document it as a deliberate custom event.", e.label))

    # Duplicate purchases within the same platform+source
    groups = defaultdict(list)
    for e in events:
        if e.name in PURCHASES and (e.transaction_id or e.event_id):
            groups[(e.platform, e.source, e.transaction_id or e.event_id)].append(e)
    for (plat, src, key), g in groups.items():
        if len(g) > 1:
            out.append(_f("duplicate-purchase","error",
                f"{len(g)} {plat} {src} purchase events share transaction/event id {key!r}.",
                "Fire purchase once per order: guard the thank-you page against refresh/re-render and dedupe server retries with an idempotency key.", g[0].label))

    # Browser/server deduplication pairing (only when both sources were supplied)
    both = {plat for plat in {e.platform for e in events}
            if {"browser","server"} <= {e.source for e in events if e.platform == plat}}
    if both:
        by_key = defaultdict(dict)
        for e in events:
            if e.platform in both and e.name in CONVERSIONS and e.event_id:
                by_key[(e.platform, e.name.lower(), e.event_id)].setdefault(e.source, e)
        for (plat, name, eid), pair in sorted(by_key.items()):
            b, s = pair.get("browser"), pair.get("server")
            if b and s:
                if b.value is not None and s.value is not None and abs(b.value - s.value) > 0.01:
                    out.append(_f("dedupe-value-mismatch","error",
                        f"{plat} {b.name}#{eid}: browser value {b.value:g} != server value {s.value:g}.",
                        "Compute value once (same tax/shipping/discount rules) and pass it to both senders.", b.label))
                if b.currency and s.currency and str(b.currency).upper() != str(s.currency).upper():
                    out.append(_f("dedupe-value-mismatch","error",
                        f"{plat} {b.name}#{eid}: browser currency {b.currency} != server currency {s.currency}.",
                        "Send the same ISO currency from both sides; convert in one place only.", b.label))
                if not any(f.event == b.label and f.rule == "dedupe-value-mismatch" for f in out):
                    out.append(_f("dedupe-matched","info",
                        f"{plat} {b.name}#{eid} is correctly paired browser+server.",
                        "No action — this is what healthy deduplication looks like.", b.label))
            elif b:
                out.append(_f("dedupe-browser-only","warning",
                    f"{plat} {b.name}#{eid} was seen in the browser but not from the server.",
                    "Check the server tag/CAPI call fired for this order (and that your server log covers the same window).", b.label))
            elif s:
                out.append(_f("dedupe-server-only","warning",
                    f"{plat} {s.name}#{eid} was seen from the server but not in the browser.",
                    "Often ad blockers/consent — but verify the browser tag fires, and that the HAR covers the full checkout.", s.label))
    order = {"error":0,"warning":1,"info":2}
    return sorted(out, key=lambda f: (order[f.severity], f.rule, f.event))

RUBRIC = {"error": 10, "warning": 4, "info": 0}

def health_score(findings: list[Finding]) -> int:
    """100 minus 10 per error and 4 per warning (info is free), floored at 0.
    Deliberately simple and printed in every report — no mystery weighting."""
    return max(0, 100 - sum(RUBRIC[f.severity] for f in findings))
