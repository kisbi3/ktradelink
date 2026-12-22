# ADR 0032 — Kiwoom ka10004 empty tails

Proposed 2026-12-22 for [#17 F2](https://github.com/kisbi3/ktradelink/issues/17#issuecomment-7933395521).
Updates the Kiwoom zero-rank rule in [ADR 0014](0014-offline-order-book-candidates.md),
[ADR 0021](0021-public-fetch-order-book.md) and [ADR 0031](0031-kiwoom-quote-prices.md).

## Evidence and limit

The [ka10004 example](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json#L3349)
contains ten price/size pairs of zero on each side. The publisher's
[plugin](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/normalize.py#L352-L370)
omits zero prices. We infer a narrower empty-tail convention from these
examples. They do not establish session state, trading halts or actual
gateway behavior. A separately authorized paper comparison is still needed.

## Decision

Read all ten ranks on each side. A contiguous suffix of zero price and
zero quantity contributes no levels. Either side or both can be empty.
Check exact decimal magnitude, so signed and padded zero prices count.
Keep positive prices with zero size. Reject a zero price with positive
size, any later populated rank after a zero pair, and every missing,
mistyped or malformed field, even beyond the requested limit.

Validate the order of all remaining ranks and apply the per-side cap last.
Rebuild the extension. The public preflight checks asymmetric truncation
and a deep gap before acquiring a token. Older builds that refused all
empty ranks fail that probe. The paper smoke check still requires a
two-sided best quote to report success. Other brokers keep their rules.
