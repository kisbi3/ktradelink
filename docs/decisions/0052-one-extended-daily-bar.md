# ADR 0052 — One daily bar with later trades for Kiwoom and Meritz

Proposed 2026-12-23 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked for a comparison of every
market choice, then for this change, and then for the choice of the market. Extends [ADR 0022](0022-bounded-regular-daily.md) and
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
- Decoding is in Python, like the other bars. The native contract stays 7.

## Markets

With `session="extended"`, `venue` chooses the market at both brokers:

| `venue` | Kiwoom `stk_cd` | Meritz `mrkt_div_code` |
| --- | --- | --- |
| `"KRX"` (default) | the code | `J` |
| `"NXT"` | the code with `_NX` | `NJ` |
| `"BROKER_COMPOSITE"` | the code with `_AL` | `TJ` |

- **`BROKER_COMPOSITE` is the existing name for one value over both markets**, as in Toss order books. These bars carry a
  `scope_description`. The library does not add KRX and NXT itself.
- Kiwoom repeats the suffix in its answer, so an answer for another market is refused. Meritz names neither the share nor the market.
- **A missing NXT day is not an error.** A share can be absent from NXT or lack days there, and no calendar tells. An empty result is
  therefore possible. Kiwoom then sends one row of empty strings. Only one such row, with every field that a bar needs, and only on NXT,
  means that there is no bar. Meritz refuses such a share with `IGW50002`, which also means other wrong input, so it stays `BrokerRejected`.
  KRX and combined bars still need every required day.
- **An unfinished NXT page is an error**, `IncompleteMarketData`: one that continues and does not reach back to the first requested day
  that is not a known closure. Meritz documents `tr_cont` as the text `1` or `0`. Without it the page counts as unfinished, and any
  other value is refused. The same rule applies to its US daily bars.
- **An empty Meritz list needs a readable success code.** The rule for damaged codes ([ADR 0037](0037-meritz-order-book.md)) needs
  valid data next to the damage. This holds for minute bars and trades too.
- `session="regular"` stays KRX only. [ADR 0053](0053-trade-lists.md) gives the same choice to trades, minute and tick bars.
- **Meritz's short KRX volume is returned as received.** The maintainer decided to document it and to do nothing else. The combined
  bars have the full volume of both markets.

## Changed values

`session="extended"` at Meritz now returns another `close`, and sometimes another `low`, for past days than before.

## Unverified

Which trades Meritz's KRX volume lacked on up to 15 of 78 days, whether a broker changes a bar later, and every day before the
compared ranges. Each broker adjusts past prices in its own way, so bars before a distribution or a split can differ a little.
