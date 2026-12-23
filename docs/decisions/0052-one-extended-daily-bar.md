# ADR 0052 — One daily bar with later trades for Kiwoom and Meritz

Proposed 2026-12-23 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked for a comparison of every
market choice and then for this change. Extends [ADR 0022](0022-bounded-regular-daily.md) and
[ADR 0038](0038-meritz-daily-and-account-reads.md). [Evidence](../brokers/daily-sessions-2026-12-23.md).

## Problem

- The same KRX daily call needed `session="regular"` at Kiwoom and `session="extended"` at Meritz.
- Meritz bars mixed two bases. Without `exch_use_yn` the prices of past days were those of the regular session, while the volume
  included later trades. The specification says that `exch_use_yn` changes nothing for `J`. The server disagreed.

## Decision

| `session` | Kiwoom | Meritz |
| --- | --- | --- |
| `"extended"` | `ka10081`, `POST /api/dostk/chart`, `stk_cd`, `base_dt`, `upd_stkpc_tp=1` | `GET /market/v1/candles/days`, `mrkt_div_code=J`, **`exch_use_yn=N`**, `mod_stpr_cls_code=0`, `from`, `to` |
| `"regular"` (default) | `ka11081`, unchanged | `UnsupportedCapability`, unchanged |

- **One call for both.** With `session="extended"` prices and volume include the KRX trades after the regular session.
  US daily bars already use this value.
- **No regular bar at Meritz.** Its regular prices come with a volume that includes later trades. The library does not label such a
  bar `regular` and does not combine answers.
- **The default stays.** Changing it would silently change the values that Kiwoom users get.
- **The rules of ADR 0022 apply to both:** one request, one page, every required date or an error. The one-year limit is Meritz's only.
  Kiwoom's answer must name the requested symbol and carry the right `api-id`. Its price signs are dropped (ADR 0031).
- KRX only. The NXT and combined charts exist at both brokers and are not offered.
- Decoding is in Python, like the other bars. The native contract stays 7.

## Changed values

`session="extended"` at Meritz now returns another `close`, and sometimes another `low`, for past days than before.

## Unverified

Which trades Meritz's KRX volume lacked on 15 of 78 days of one share, whether a broker changes a bar later, and every day before the
compared ranges. Each
broker adjusts past prices in its own way, so bars before a distribution or a split can differ a little.
