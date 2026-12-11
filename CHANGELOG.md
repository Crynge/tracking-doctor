# Changelog

## 0.1.0 — 2026-12-11
- First release: HAR (GA4 collect incl. batched POSTs, Meta Pixel), Meta CAPI
  JSON, and generic event-log inputs, combinable in one run.
- Rules: missing event_id, browser/server dedupe pairing and value/currency
  mismatch, duplicate purchases, value/currency, GA4 ids, best-effort consent
  signals, redacted PII detection, CAPI 7-day staleness, event-name typos.
- Transparent health score, terminal/Markdown/JSON reports, CI exit codes,
  synthetic planted-bug examples, bundled Agent Skill.
- Free/offline guarantee made explicit: the core audit needs no API key, account,
  or network, with no telemetry or bundled keys. Optional `--explain` drafts a
  developer fix ticket with the user's own OpenAI-compatible key
  (`TRACKING_DOCTOR_LLM_*`, `OPENAI_API_KEY` fallback) or a local Ollama server,
  from sanitised findings only — never raw HAR data, URLs/query strings, or ids.
  No key or a failed call is a one-line skip, exit codes unchanged.
