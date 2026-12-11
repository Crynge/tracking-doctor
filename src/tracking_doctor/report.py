from __future__ import annotations
import json
from collections import Counter
from .models import Event, Finding
from .rules import health_score, redact, RUBRIC

def _summary(events, findings):
    c = Counter(f.severity for f in findings)
    return c, health_score(findings)

def terminal(events: list[Event], findings: list[Finding]) -> str:
    c, score = _summary(events, findings)
    kinds = Counter(f"{e.platform}/{e.source}" for e in events)
    lines = [f"Tracking Doctor — {len(events)} events ({', '.join(f'{k} {v}' for k,v in sorted(kinds.items())) or 'none'})",
             f"Health score: {score}/100  (100 - {RUBRIC['error']}/error - {RUBRIC['warning']}/warning; info free)",
             f"Findings: {c['error']} errors, {c['warning']} warnings, {c['info']} info", ""]
    icon = {"error":"✗","warning":"!","info":"✓"}
    for f in findings:
        lines += [f"{icon[f.severity]} [{f.severity}] {f.rule} — {f.message}",
                  f"    fix: {f.fix}"]
    return redact("\n".join(lines)) + "\n"

def markdown(events, findings) -> str:
    c, score = _summary(events, findings)
    lines = ["# Tracking Doctor report", "",
             f"- Events: **{len(events)}**", f"- Health score: **{score}/100** "
             f"(100 − {RUBRIC['error']} per error − {RUBRIC['warning']} per warning; info free)",
             f"- Findings: {c['error']} errors, {c['warning']} warnings, {c['info']} info", "",
             "| Severity | Rule | Finding | Fix |", "|---|---|---|---|"]
    for f in findings:
        esc = lambda s: s.replace("|", "\\|")
        lines.append(f"| {f.severity} | `{f.rule}` | {esc(f.message)} | {esc(f.fix)} |")
    lines += ["", "_Audit generated locally by tracking-doctor; personal data patterns are redacted. The core audit sends nothing anywhere (the optional --explain ticket, if present below, was drafted from sanitised findings only)._"]
    return redact("\n".join(lines)) + "\n"

def as_json(events, findings) -> str:
    c, score = _summary(events, findings)
    payload = {"health_score": score, "rubric": RUBRIC, "event_count": len(events),
               "counts": {k: c[k] for k in ("error","warning","info")},
               "findings": [f.to_dict() for f in findings],
               "events": [{k: v for k, v in e.to_dict().items() if k != "params"} for e in events]}
    return redact(json.dumps(payload, indent=2)) + "\n"

FORMATS = {"terminal": terminal, "markdown": markdown, "json": as_json}
