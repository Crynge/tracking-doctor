# Examples — the answer key

Fully synthetic. `checkout.har` + `capi-events.json` plant one of almost everything:

- GA4 `add_to_carts` — typo of `add_to_cart`, no session id, no consent signals
- GA4 `purchase` twice for `ord-1001` — thank-you page refresh duplicate
- an email address in the thank-you page URL — PII leak (redacted in reports)
- Meta Pixel `Purchase` 4999 INR vs CAPI `Purchase` 4499 INR — value mismatch
- Meta `Lead` with no `event_id`
- CAPI `Purchase` 12 days old (past Meta's 7-day window), no currency, server-only

Run with `--now 2026-12-11T12:00:00Z` so the staleness finding is reproducible.
`events.json` shows the generic server-log schema with one healthy event.
