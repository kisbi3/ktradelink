# ADR 0022 — Bounded regular-session daily candles

Proposed for independent review on 2026-12-12 KST. Relates to
[Issue #17](https://github.com/kisbi3/ktradelink/issues/17).
Based on [#49](https://github.com/kisbi3/ktradelink/pull/49) at
`6c392792d849ca939be0634a3201336104314215` for method discovery and quote
transport. No dependency on #50. Maintainer approval is pending.

## Problem

The private daily candidates in ADRs 0019 and 0020 rely on caller-provided
session context. The public Candle model requires regular-session bars.
Kiwoom now documents a dedicated regular route with its own response array.
See the [six-broker evidence](../brokers/daily-regular-ohlcv-2026-12-12.md).

## Proposed behavior

- Expose [fetch_ohlcv](../usage/public-fetch-ohlcv.md) for Kiwoom KRX only.
  Both configurations remain `documented_candidate`. Append live and paper
  daily discovery rows after ticker and book. Filter by method and environment.
  The static v0.1 specification and capability matrix remain proposals.
- Use the bounded subset of [the history draft](../specifications/market-data-v0.1-draft.md).
  Require an explicit keyword `adjustment="adjusted"` in place of the draft's
  raw default. Reject unbounded/recent mode. Accept only daily regular data,
  exact nonnegative integer UTC-ms bounds and an optional positive integer cap.
- Derive the first and last Asia/Seoul midnight labels inside `[since, until)`.
  No labels means an empty tuple with no I/O. Use the last label as the
  adjustment base for the entire query. Changing only the output limit cannot
  change that base. Apply the lower bound and output cap locally.
- The method has a one-page budget. Require a validated candle for every
  calendar label up to the requested cap or the end, whichever comes first.
  Daily labels are unique. Once every such slot is occupied, no older in-range
  label can displace the prefix. Older rows outside the lower bound are
  validated and discarded. Dates after the requested base invalidate the page.
  Any missing required date raises `IncompleteMarketData`, including weekends,
  holidays, suspensions and an empty page. This deliberately limits multi-day
  use until a verified calendar or equivalent coverage proof is available.
  There is no inferred history boundary, pagination or retry.
- Use a separate exact plan type and rebuild it before sending. Existing
  offline plans remain ineligible. Require the original request binding,
  HTTP 200, a matching API ID, an integer success code, an exact symbol echo
  and the ka11081 array. Do not preserve header values or response text in
  public data or errors. Use ADR 0017 for recognized body failures after
  API ID validation. No token refresh or retry within the failing call.
- Native extension contract 4 adds an isolated ka11081 entry point. Rebuild
  the extension alongside the Python SDK. The Python models remain usable
  without it. Probe an exact synthetic bar and a mismatched symbol before
  token issuance. All prices retain Decimal precision. Zero quantities are
  valid. The current price populates `close` with `complete=None`.
- Keep the existing explicit network and unverified-route gates, token lease
  checks, TLS and byte limits. No authorization for gateway tests, order
  placement or account access follows from this proposal.

## Review and outstanding evidence

Reproduce with `python -m pytest -q tests bindings/python/tests` after
installing matching wheels, plus the locked core and decoder tests.
Review the interval policy, current-price interpretation, session scope and
contract bump independently. A later proposal can address sparse calendars,
rate scheduling, retention and cursors using authorized evidence.
