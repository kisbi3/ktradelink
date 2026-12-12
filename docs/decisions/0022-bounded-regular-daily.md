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
- Apply the [2020–2026 KRX equity closure list](../brokers/krx-regular-closures-2026-12-12.md)
  at request and coverage time. The value object remains calendar-independent
  as in ADR 0003. A window of known closures alone returns an empty tuple
  before native preflight or token acquisition. For other windows keep the
  last midnight as the adjustment base even when it falls on a closure.
  Do not silently move the base to an earlier trading date.
- The public method has a one-page budget. Require a validated candle for
  every date except a documented closure, through the earliest requested
  count or the end of the interval. Outside the snapshot every date still
  needs a bar. Iterate only as far as the required prefix or first gap.
  Validate older rows and rows past the cap before slicing. Any bar on a
  known closure, duplicate date or date after the base invalidates the page.
  Suspensions and new listings are never inferred from an absent bar.
- Classify the optional continuation headers without retaining their contents.
  A valid continuation hint can distinguish an incomplete first page from
  missing coverage without a hint. Neither case is evidence of the end of
  history. Raise `IncompleteMarketData` for both. Reject ambiguous headers
  on a success response. Mapped body errors retain precedence.
- Rehearse continuation privately with up to eight synthetic in-memory pages
  of at most 1 MiB each. These are local bounds. Pin each fixture to the
  same canonical plan object and check the exact cursor chain, API ID, HTTP
  status and typed body. Reject cycles, empty continuing pages, overlaps
  and pages after termination. Merge sorted rows without relying on page
  direction. Prove the same prefix over the entire union. No fixture or
  cursor enters the HTTPS request path.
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
contract bump independently. Verify exchange exceptions, historical page
boundaries, overlap, session provenance, cursor expiry, quota and retention
with authorized evidence before proposing automatic network continuation.
