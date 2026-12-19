# ADR 0023 — Client pacing, listings and additional quote sources

Proposed on 2026-12-19 KST for [#17](https://github.com/kisbi3/ktradelink/issues/17)
and [#2](https://github.com/kisbi3/ktradelink/issues/2). Based on the merge of
#51. Requires independent review and maintainer approval. Publisher fields,
versions and uncertainties are in the [evidence ledger](../brokers/market-data-controls-2026-12-19.md).

## Decisions proposed

- Offer opt-in, thread-safe pacing per client and request group. Refuse
  bursts locally before issuing a new token when possible. Reserve a slot
  after TLS and binding checks, before writing. Charge ambiguous writes.
  This avoids scheduling sleeps and automatic retries. Callers coordinating
  several clients or processes still own their combined quota.
- Enforce the token lifetime and existing reuse margin with both wall and
  elapsed time in public clients. Sample both clocks before the token write
  so a delayed response or clock rollback cannot add lifetime on receipt.
  Private deterministic replays retain their
  supplied clocks. Discard only the lease actually rejected, under one lock.
- Expose a frozen Market per active listing via a tuple. Require one board
  because each board has a distinct request. No hidden second call. Scope
  the cache by client and board for 24 hours, with explicit reload, no
  persistent storage and no silent stale fallback on failure.
- Add only DB HOGA KRX and explicit Toss BROKER_COMPOSITE to the public
  order-book candidates of ADR 0021. Preserve full depth validation before
  limiting, including variable length and crossed books for Toss. Meritz is
  offline only. LS exchange attribution remains unresolved.
- Keep the public regular-only Candle contract in ADR 0022. Private KIS,
  Toss and Meritz SourceDay values preserve their literal selectors and page
  scope without filling gaps or assigning regular-session provenance.
- Version 5 of the private native contract requires rebuilding matched wheels.
  The Python and Rust layers keep their existing responsibilities. No JSON,
  network or secrets enter the core.

## Costs and follow-ups

Discovery now returns two rows for each of four methods. Select by method,
environment and venue. Existing KRX-only calls cannot silently receive a
composite book. The client cache may lag a publisher update until reloaded.
Only Toss currently supplies a one-request domestic board with this contract.
KIS and Meritz use files, Kiwoom and LS paging needs confirmation and DB has
conflicting field evidence. See the [master ledger](../brokers/symbol-master-evidence-2026-11-05.md).
Additional listing adapters, a broader session model and live verification
are separate decisions. No new entitlement, reuse right or account access
is implied.
