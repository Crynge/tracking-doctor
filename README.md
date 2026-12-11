# tracking-doctor

**Feed it a HAR file or event JSON and it checks your tracking like a specialist:**
missing `event_id`s, broken browser/server deduplication, consent gaps, malformed
GA4/Meta payloads, duplicate purchases, personal data leaking into URLs — each
finding with a severity and the concrete fix.

Offline by design. The audit uploads, crawls, and sends nothing anywhere; a HAR
file can contain sensitive session data, and it should never leave your machine
to be "analysed". The only network code in the repo is an opt-in `--explain`
flag that drafts a fix ticket with *your own* LLM key (or a local Ollama) from
sanitised findings — never the HAR. See
[Free, and bring your own key](#free-and-bring-your-own-key). Python 3.11+,
standard library only, zero dependencies.

Built by [Sameer Alam](https://github.com/Crynge), a performance marketer who has
debugged enough GA4 + server-side GTM + Meta CAPI setups at 1 a.m. to want the
checklist automated.

## Quick start

```bash
git clone https://github.com/Crynge/tracking-doctor
cd tracking-doctor
pip install -e .            # or skip installing: PYTHONPATH=src python3 -m tracking_doctor ...
tracking-doctor examples/checkout.har examples/capi-events.json --now 2026-12-11T12:00:00Z
```

Real output from the bundled synthetic example (a checkout with planted bugs —
see `examples/README.md` for the answer key):

```text
Tracking Doctor — 8 events (ga4/browser 4, meta/browser 2, meta/server 2)
Health score: 24/100  (100 - 10/error - 4/warning; info free)
Findings: 6 errors, 4 warnings, 0 info

✗ [error] dedupe-value-mismatch — meta Purchase#ord-1001: browser value 4999 != server value 4499.
    fix: Compute value once (same tax/shipping/discount rules) and pass it to both senders.
✗ [error] duplicate-purchase — 2 ga4 browser purchase events share transaction/event id 'ord-1001'.
    fix: Fire purchase once per order: guard the thank-you page against refresh/re-render and dedupe server retries with an idempotency key.
✗ [error] missing-currency — Purchase has no currency.
    fix: Send an ISO 4217 code (USD, INR, GBP...) alongside value.
✗ [error] missing-event-id — Lead has no event_id, so browser/server copies cannot be deduplicated.
    fix: Generate one unique id per conversion (e.g. the order id or a UUID) and send the SAME event_id from browser and server.
✗ [error] pii-in-params — Parameter 'dl' appears to contain personal data: https://shop.example/thanks?email=[redacted-email]
    fix: Never send raw email/phone in URLs or event params. Remove it, or hash per the platform's user-data spec where that is explicitly supported.
✗ [error] stale-timestamp — CAPI Purchase event_time is 12 days old; Meta rejects server events older than 7 days.
    fix: Send events in near-real time; backfills older than 7 days will not be accepted.
! [warning] consent-signals-absent — GA4 add_to_carts carries no gcs/gcd consent signals (best-effort check).
    fix: If you run Google consent mode / a CMP, verify defaults are set before the tag loads. Outside consent-mode setups this can be legitimate.
! [warning] dedupe-server-only — meta Purchase#ord-0990 was seen from the server but not in the browser.
    fix: Often ad blockers/consent — but verify the browser tag fires, and that the HAR covers the full checkout.
! [warning] event-name-typo — Event name 'add_to_carts' is not standard — did you mean 'add_to_cart'?
    fix: Rename to 'add_to_cart' everywhere (browser, server, and any conversions built on it), or document it as a deliberate custom event.
! [warning] ga4-missing-ids — GA4 add_to_carts is missing its session id (sid).
    fix: Check the GA4 config tag fires before events and cookies are not blocked/stripped before the hit.
```

Exit code is `1` when errors exist, so it drops straight into CI
(`--fail-on warning|never` to tune, `2` means the input could not be read).

## How to export a HAR (60 seconds)

1. Open your site in Chrome, press **F12** → **Network** tab.
2. Tick **Preserve log** (otherwise the checkout redirects wipe the evidence).
3. Do the journey you want audited: land, add to cart, checkout, purchase.
   Use a test order. Never audit with a real customer's session.
4. Right-click any request → **Save all as HAR with content**.
5. `tracking-doctor your-export.har` — add your server/CAPI log as a second
   file to get the deduplication checks.

⚠️ HAR files can contain cookies and tokens. Treat them like credentials: keep
them local, delete them when done, never attach one to a public issue.
tracking-doctor reads only GA4/Meta request parameters, drops CAPI `user_data`
values entirely, and redacts email/phone patterns from every report.

## What it checks

| Rule | Severity | What it catches |
|---|---|---|
| `missing-event-id` | error | Conversion with no `event_id` — browser/server copies cannot dedupe |
| `dedupe-value-mismatch` | error | Paired browser/server events disagree on value or currency |
| `dedupe-browser-only` / `dedupe-server-only` | warning | One side of the pair never arrived |
| `dedupe-matched` | info | Healthy pairing, confirmed explicitly |
| `duplicate-purchase` | error | Same transaction/event id purchased twice on one side |
| `missing-value` / `missing-currency` | error/warning | No value, zero value, missing or non-ISO currency |
| `ga4-missing-ids` | error/warning | Missing measurement (`tid`), client (`cid`) or session (`sid`) id |
| `consent-signals-absent` | warning | No `gcs`/`gcd` on a GA4 hit *(best-effort, see below)* |
| `pii-in-params` | error | Email/phone patterns in URLs or params (redacted in the report) |
| `stale-timestamp` | error/warning | CAPI `event_time` older than Meta's 7-day window, or in the future |
| `event-name-typo` | warning | `add_to_carts`, `Purchase` in GA4… with the closest standard name |
| `no-events` | error | Inputs contained no recognisable GA4/Meta events |

**Health score** is deliberately boring and printed in every report:
100 − 10 per error − 4 per warning, info free, floored at 0. It is a triage
number, not a benchmark — one duplicated purchase matters more than the score says.

**Confidence, honestly:** deduplication by event name + `event_id`, purchase
value/currency, and Meta's 7-day CAPI window are documented platform behaviour.
Consent detection is best-effort: `gcs`/`gcd` appear when Google consent mode is
in play, and their absence can be legitimate outside consent-mode setups, so it
is a warning, never an error. Event-name typo detection only fires when a name
is *close* to a standard one — deliberate custom events are left alone.

## Inputs

Combine any number of files in one run; deduplication checks activate per
platform when both browser and server events are present.

1. **HAR** — GA4 hits (`google-analytics.com/g/collect`, `analytics.google.com`,
   including batched POST bodies) and Meta Pixel hits (`facebook.com/tr`) are
   extracted; everything else is ignored.
2. **Meta CAPI JSON** — `{"data": [{"event_name", "event_time", "event_id",
   "custom_data": {"value", "currency", ...}, "user_data": {...}}]}`.
   `user_data` values are never copied into the analysis, only which keys existed.
3. **Generic event log** — for server-side GTM or your own logger:

```json
{"events": [{"platform": "ga4", "source": "server", "name": "purchase",
  "event_id": "ord-2001", "timestamp": "2026-12-11T11:00:00Z",
  "value": 79.0, "currency": "USD", "transaction_id": "ord-2001", "params": {}}]}
```

Timestamps accept ISO 8601, Unix seconds, or Unix milliseconds.

## Reports

```bash
tracking-doctor site.har capi.json                    # terminal
tracking-doctor site.har --format markdown -o audit.md
tracking-doctor site.har --format json                # for CI / jq / dashboards
tracking-doctor site.har --now 2026-12-11T12:00:00Z  # reproducible staleness checks
```

JSON reports include findings and normalised events *without* raw params.

## Free, and bring your own key

tracking-doctor is free and MIT licensed, and the whole audit — every rule,
every report format, the health score, the CI exit codes — runs offline with
**no API key, no account, no paid service, and no dependencies**. No telemetry,
no analytics, no bundled keys, no phone-home of any kind. If you never set an
environment variable, nothing in this repo opens a network connection.

There is exactly one optional extra, off unless you ask for it: `--explain`
turns the findings into a developer-ready fix ticket (priority order, grouped
by root cause, acceptance criteria with DebugView / Test Events verification
steps), using a key **you** supply. Any OpenAI-compatible endpoint works, via
the standard library's `urllib` — still zero dependencies.

```bash
export TRACKING_DOCTOR_LLM_API_KEY=...        # or reuse an existing OPENAI_API_KEY
tracking-doctor site.har capi.json --explain

# Or fully local and keyless, with Ollama's OpenAI-compatible endpoint:
export TRACKING_DOCTOR_LLM_BASE_URL=http://localhost:11434/v1
export TRACKING_DOCTOR_LLM_MODEL=llama3.1     # the default for local endpoints
tracking-doctor site.har capi.json --explain
```

| Variable | Default | Notes |
|---|---|---|
| `TRACKING_DOCTOR_LLM_API_KEY` | — | Falls back to `OPENAI_API_KEY`; not needed for a local endpoint, and an `OPENAI_API_KEY` in your environment is never sent to one |
| `TRACKING_DOCTOR_LLM_BASE_URL` | `https://api.openai.com/v1` | Any OpenAI-compatible base URL, including local Ollama |
| `TRACKING_DOCTOR_LLM_MODEL` | `gpt-4o-mini` (`llama3.1` locally) | Whatever your endpoint serves |

No key configured? `--explain` prints one line saying so and exits with the
same code the audit earned — no error, no nagging, and no reminder on runs
where you didn't ask. A failed LLM call is the same one-line skip; your CI
result never depends on an optional extra.

**What `--explain` sends, precisely.** HAR data is sensitive, so the AI layer
is built to be unable to see it. It receives only aggregate counts (events by
platform/source, health score, finding counts) and the findings themselves,
scrubbed first:

- **Never sent:** the HAR or JSON files, raw request/response payloads, headers,
  cookies, event parameters, CAPI `user_data`, file names, timestamps, URLs,
  query strings, event/transaction/order ids, email or phone patterns, or
  `token=`/`session=`-style values. A `pii-in-params` finding contributes only
  the parameter *name* — the offending value is dropped, not just redacted.
- **Sent:** rule names, severities, the sanitised finding messages and suggested
  fixes, and the counts above. Note that finding messages can include event
  names and purchase values/currencies (e.g. "browser value 4999 != server
  value 4499") — if even that is too much for a hosted model, use local Ollama,
  where nothing leaves the machine at all.

The developer takes the real ids from your local report; the ticket says so.
And it is a draft: check it before filing, the same as any AI output. The
scrubbing is covered by tests that feed the layer findings containing a URL
with a query string, an email, a token, and order ids, and assert none of it
reaches the (mocked) transport.

## Use it from an AI agent

`skills/tracking-doctor/SKILL.md` is a bundled Agent Skill: point your agent at
this repo and it will know how to run an audit, read the findings, and — the
important part — never upload the HAR anywhere.

## FAQ

**Does it crawl my site or fire test events?** No. Live crawling and sending
events are explicit non-goals: an auditor should not pollute the data it audits.
You record, it reads.

**Why is my server-only Purchase a warning, not an error?** Because it is often
correct: ad blockers and consent choices legitimately stop browser tags. It is
worth a look, not an alarm.

**My GA4 events have different param names.** Tag setups vary; the parser tries
the common spellings (`ep.event_id`, `event_id`, `epn.value`, `cu`, `ti`, …).
If yours differs, that is a welcome PR with a synthetic fixture.

**Can it verify Events Manager / DebugView received things?** No — it audits
what *left* the browser and server. Pair it with DebugView and Test Events for
the receiving end.

**Is the consent check a compliance verdict?** Absolutely not. It notices absent
signals. Consent compliance is a legal and implementation question far bigger
than two query parameters.

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Stdlib only, tests for every rule, both parsers, and redaction. See
`CONTRIBUTING.md`. MIT licensed.
