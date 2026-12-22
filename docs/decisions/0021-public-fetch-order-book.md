# ADR 0021 — Experimental public KRX order books

Proposed for independent review on 2026-12-12 KST. Base
`f41e19663d8d091c911acd8877765a15f7ed64f3`, [Issue #17](https://github.com/kisbi3/ktradelink/issues/17).
This extends ADR 0014's offline scope for two routes. ADRs 0013, 0016 and
0017 still govern opt-in, symbol checks and error handling.

## Why

The SDK already has typed books, ten-level decoders and two KRX request
templates. Requiring callers to wire them to HTTPS themselves would bypass
the client's network gate, shared token lifecycle and redacted errors.

## Decision

- Add `BrokerClient.fetch_order_book(symbol, *, venue="KRX", limit=None, params=None)`
  returning the existing immutable `OrderBook`. Use keyword-only options as in
  the #17 handoff. The older section 2 sketch allowed a positional limit.
- Only KIS and Kiwoom KRX, live and paper configurations, are
  `documented_candidate`. LS lacks a KRX selector for its decoded route.
  DB, Toss and Meritz have no enabled book route. Meritz remains blocked
  at connect ([ADR 0037](0037-meritz-order-book.md) enables Meritz live). The draft capability matrix stays a design artifact.
- Discovery now lists rows for both methods. The two ticker rows remain
  first in `capabilities(broker)`, followed by two book rows. The client
  returns both rows for its own environment. Key by method and environment.
- Validate arguments before any token or quote. Require the existing
  network opt-in and unverified-capability acknowledgement. Before the
  first book request, independently check the installed decoder on a
  synthetic book with a two-level cap and a second input with a zero
  placeholder at rank ten. Even after a successful ticker probe the book
  probe must pass. No native API or contract-version change.
- Rebuild the canonical plan for its exact class at the transport boundary.
  Reuse the same client token lease, single-flight guard, TLS requirements,
  response identity check and delivery semantics. One call issues at most
  one token request and one quote request, with no retry. The status gate
  requires KIS string `rt_cd="0"` or Kiwoom integer `return_code=0`. Apply
  ADR 0017 on errors. A rejected token is dropped for a later explicit call.
- Validate all ten ranks on both sides before applying the per-side cap.
  Reject unknown signs, placeholders and missing levels even outside the
  cap. Check model type, broker, venue, symbol and both depths on return.
  No exchange timestamp, retrieval time or raw response metadata is added.

## Evidence and verification limits

See the [publisher ledger and December recheck](../brokers/order-book-evidence-2026-11-05.md)
and [usage guide](../usage/public-fetch-order-book.md). The paths and field
names are documented. Neither response establishes symbol or venue provenance.
Live and paper acceptance, actual types, error coverage and market-data rights
remain unverified. No real credential, gateway, account or order was used or
authorised. Mocked HTTPS tests exercise both environments and the installed
wheel check exercises both native probes.
