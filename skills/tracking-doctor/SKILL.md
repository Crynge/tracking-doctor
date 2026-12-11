---
name: tracking-doctor
description: Audit GA4 and Meta Pixel/CAPI tracking offline from a HAR export and/or event JSON — deduplication, missing event_ids, duplicate purchases, consent signals, PII leaks. Use when a user asks why conversions double-count, don't match, or wants a tracking audit.
---

# Tracking Doctor

1. **Privacy first.** A HAR can contain cookies/tokens. Never upload it, paste it
   into a web tool, or quote raw request URLs. Run locally; share only the
   redacted report. If the user has no HAR yet, give them the 60-second export
   steps from the repo README (Network tab, Preserve log, test order).
2. Run: `tracking-doctor <har> [capi-or-server.json] --format json`
   (from a clone without installing: `PYTHONPATH=src python3 -m tracking_doctor ...`).
   Deduplication checks need both browser and server files for the same platform
   and the same time window — ask for the server log if only a HAR was supplied.
3. Report errors before warnings, group by root cause (a missing event_id and a
   browser-only pair are usually one bug), and give the fix from each finding.
4. Be honest about confidence: consent-signal absence is best-effort and can be
   legitimate; server-only events are often ad blockers/consent. The health
   score is triage, not a benchmark. This tool audits what left the browser and
   server — recommend DebugView / Meta Test Events for the receiving end.
5. Exit codes: 0 clean, 1 findings at/above --fail-on, 2 unreadable input.
6. The audit is free, offline, and needs no API key. `--explain` is an optional
   bring-your-own-key extra (or local Ollama) that drafts a developer fix
   ticket from sanitised findings only — no HAR data, URLs, query strings, or
   ids. Only add it when the user asks for a ticket and has a key/Ollama
   configured; with neither it prints a one-line skip, which is not a failure
   to work around by uploading anything anywhere.
