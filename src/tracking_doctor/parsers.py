"""Parsers for HAR exports and JSON event logs. Offline only: files in, events out.

Platform notes (what we rely on, and no more):
- GA4 browser hits go to google-analytics.com/g/collect (or analytics.google.com)
  with short query params: tid (measurement id), cid (client id), sid (session id),
  en (event name), ep.<name> / epn.<name> (string/number event params), and consent
  signals gcs/gcd when Google consent mode is in play.
- Meta Pixel hits go to facebook.com/tr with ev (event name), id (pixel id),
  cd[value]/cd[currency] custom data, and eid/event_id when deduplication is set up.
- Meta Conversions API (CAPI) payloads are {"data": [{event_name, event_time,
  event_id, custom_data, user_data}, ...]}.
Param naming in the wild varies by tag setup, so lookups try the common spellings.
"""
from __future__ import annotations
import json
from pathlib import Path
from urllib.parse import urlparse, parse_qsl
from .models import Event, parse_time, to_float

def _first(d: dict, *keys):
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return None

def _ga4_event(p: dict, when, origin: str) -> Event:
    return Event(
        platform="ga4", source="browser", name=str(p.get("en") or "(unknown)"),
        event_id=_first(p, "ep.event_id", "event_id", "ep.eventId"),
        timestamp=when,
        value=to_float(_first(p, "epn.value", "ep.value", "value")),
        currency=_first(p, "ep.currency", "cu", "currency"),
        transaction_id=_first(p, "ep.transaction_id", "ti", "transaction_id"),
        params=dict(p), origin=origin)

def _meta_pixel_event(p: dict, when, origin: str) -> Event:
    return Event(
        platform="meta", source="browser", name=str(p.get("ev") or "(unknown)"),
        event_id=_first(p, "eid", "event_id", "cd[event_id]"),
        timestamp=when,
        value=to_float(_first(p, "cd[value]", "value")),
        currency=_first(p, "cd[currency]", "currency"),
        transaction_id=_first(p, "cd[transaction_id]", "cd[order_id]", "transaction_id"),
        params=dict(p), origin=origin)

def parse_har(data: dict, origin: str = "") -> list[Event]:
    events = []
    for entry in data.get("log", {}).get("entries", []):
        req = entry.get("request", {})
        url = req.get("url", "")
        u = urlparse(url)
        host, path = (u.hostname or ""), u.path
        params = dict(parse_qsl(u.query, keep_blank_values=True))
        for q in req.get("queryString", []) or []:
            params.setdefault(q.get("name", ""), q.get("value", ""))
        post = req.get("postData") or {}
        for q in post.get("params", []) or []:
            params.setdefault(q.get("name", ""), q.get("value", ""))
        if post.get("text") and "=" in post["text"] and not post["text"].lstrip().startswith("{"):
            # GA4 sometimes batches hits as newline-separated query strings.
            lines = [l for l in post["text"].splitlines() if "=" in l]
            if len(lines) > 1 and "google-analytics" in host or len(lines) > 1 and "analytics.google" in host:
                for line in lines:
                    merged = {**params, **dict(parse_qsl(line))}
                    events.append(_ga4_event(merged, parse_time(entry.get("startedDateTime")), origin or host))
                continue
            for k, v in parse_qsl(post["text"]):
                params.setdefault(k, v)
        when = parse_time(entry.get("startedDateTime"))
        if (host.endswith("google-analytics.com") or host == "analytics.google.com") and "collect" in path:
            events.append(_ga4_event(params, when, origin or host))
        elif host.endswith("facebook.com") and path.rstrip("/") == "/tr":
            events.append(_meta_pixel_event(params, when, origin or host))
        # everything else in the HAR is ignored on purpose
    return events

def _capi_event(item: dict, origin: str) -> Event:
    cd = item.get("custom_data") or {}
    # user_data is deliberately NOT copied into params: it can hold hashed or,
    # in broken setups, raw personal data. We only note which keys were present.
    params = {k: v for k, v in item.items() if k not in ("user_data", "custom_data")}
    params.update({f"custom_data.{k}": v for k, v in cd.items()})
    params["_user_data_keys"] = sorted((item.get("user_data") or {}).keys())
    return Event(
        platform="meta", source="server", name=str(item.get("event_name") or "(unknown)"),
        event_id=item.get("event_id"), timestamp=parse_time(item.get("event_time")),
        value=to_float(cd.get("value")), currency=cd.get("currency"),
        transaction_id=_first(cd, "transaction_id", "order_id"),
        params=params, origin=origin)

def _generic_event(item: dict, origin: str) -> Event:
    params = dict(item.get("params") or {})
    for k, v in item.items():
        params.setdefault(k, v)
    return Event(
        platform=str(item.get("platform", "ga4")).lower(),
        source=str(item.get("source", "server")).lower(),
        name=str(_first(item, "name", "event_name") or "(unknown)"),
        event_id=item.get("event_id"),
        timestamp=parse_time(_first(item, "timestamp", "event_time", "time")),
        value=to_float(item.get("value")), currency=item.get("currency"),
        transaction_id=_first(item, "transaction_id", "order_id"),
        params=params, origin=origin)

def parse_json(data, origin: str = "") -> list[Event]:
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        return [_capi_event(i, origin) for i in data["data"] if isinstance(i, dict)]
    items = data.get("events") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("JSON must be a CAPI {\"data\": [...]}, {\"events\": [...]}, or a list of events")
    out = []
    for i in items:
        if not isinstance(i, dict):
            continue
        out.append(_capi_event(i, origin) if ("custom_data" in i or "user_data" in i) else _generic_event(i, origin))
    return out

def load_file(path: str | Path) -> list[Event]:
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "log" in data:
        return parse_har(data, origin=p.name)
    return parse_json(data, origin=p.name)

def load_files(paths) -> list[Event]:
    events: list[Event] = []
    for path in paths:
        events.extend(load_file(path))
    return events
