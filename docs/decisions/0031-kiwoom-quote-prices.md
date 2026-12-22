# ADR 0031 — Kiwoom REST quote price magnitudes

Accepted 2026-12-22 by [maintainer decision on F1](https://github.com/kisbi3/ktradelink/issues/17#issuecomment-7933449105).
This is a narrow exception to the price-sign rule in [AGENTS.md](../../AGENTS.md)
and supersedes the sign rejection in [ADR 0006](0006-six-broker-feature-first-ticker-decoders.md)
and [ADR 0014](0014-offline-order-book-candidates.md) for these fields only.

## Decision

Accept an optional single ASCII `+` or `-` before unsigned fixed-decimal text.
Keep the exact magnitude and decimal scale. Discard the sign. Empty digits,
multiple signs, whitespace, exponents and JSON numbers fail.

| Route and price fields | Zero with or without a sign |
| --- | --- |
| ka10001 `cur_prc` | Reject as `InvalidPrice`. |
| ka10001 `open_pric`, `high_pric`, `low_pric` | Return `None` for that field. |
| ka10004 `sel_fpr_bid`, `buy_fpr_bid` and both sides' `2th_pre_bid` through `10th_pre_bid` | Keep rejecting zero with quantity zero as `UnverifiedEmptyLevel` and with positive quantity as `InvalidPrice`. F2 remains open. |

Validate all source ranks before applying the output limit. Quantities,
volume, change amounts and rates, [ka11081 daily bars](../brokers/daily-regular-ohlcv-2026-12-12.md),
other routes and other brokers retain their existing rules. Native contract 7
and signed ticker and book probes catch stale decoders before token requests.

## Evidence and limits

The [F1 review](https://github.com/kisbi3/ktradelink/issues/17#issuecomment-7933395521)
compared `cur_prc` with direction codes across the pinned
[REST examples](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json#L1820)
(blob `15ee3a916d266a0e4c0a4f77e286e4ec9017ca84`). It found 114 plus
signs with up codes and 81 minus signs with down codes, with no opposite
pairs. Some moves were unsigned, other codes occurred and 31 examples
could not be parsed. The ka10001 example includes `open_pric="-0"`.

Kiwoom's [price helper](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/normalize.py#L50-L53)
uses magnitude for direction-marked prices, including
[both ka10004 sides](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/normalize.py#L352-L370).
Neither ka10001 nor ka10004 has its own signed nonzero example. Applying
this rule to both is an inference. During the first separately authorized
Kiwoom paper read, compare the magnitude with the broker's displayed price.
Later [paper reads](../brokers/kiwoom-paper-reads-2026-12-22.md) decoded plausible
prices, but recorded neither raw signs nor a ticker or book screen comparison.
