# ADR 0055 — Real-time quotes of KRX, NXT or both

Proposed 2026-12-24 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked for the market choice of
[ADR 0052](0052-one-extended-daily-bar.md) to [ADR 0054](0054-quotes-of-each-market.md) in `stream` too. Extends
[ADR 0051](0051-real-time-quotes.md), whose safety rules all stay. Market data only.

## Evidence

- [Kiwoom-REST-API specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json),
  `0B` and `0D`: `item` is the code for KRX, with `_NX` for NXT and `_AL` for both. Its
  [portal page](https://openapi.kiwoom.com/guide/apiGuideContents/14/0B) gives `KRX` and `NXT` as values of `9081`. Both read 2026-12-24.
- [Meritz Open API specification](https://openapi.imeritz.com/api-spec/download/json), generated 2026-12-23 17:27:06.

| `venue` | Kiwoom `item`, trades and book | Meritz trades | Meritz book |
| --- | --- | --- | --- |
| `"KRX"` (default) | the code | `ohhts_stck_cntg` | `ohhts_stck_aspr` |
| `"NXT"` | the code with `_NX` | `ohhts_nxt_cntg` | none published, none found |
| `"BROKER_COMPOSITE"` | the code with `_AL` | `ohhts_unt_cntg` | none published, none found |

## Decision

- **Only the name of the subscription changes.** Meritz's three trade feeds have the same fields, and the combined one adds `exch_code`.
- **A channel that does not exist is refused** with `stream_channel_not_enabled` before anything is sent. This happens at Meritz for books of NXT and
  of both markets, also with the default `channels`. A KRX book is never sent instead. The maintainer asked for
  [a search with likely names](../brokers/market-hours-2026-12-24.md#search-for-a-real-time-book-of-nxt-at-meritz). Meritz refused them, and it was decided
  on 2026-12-24 to leave it at that. `fetch_order_book` reads both books, one request at a time.
- **A refusal of Meritz without a header is a refusal.** That search showed the shape: `rsp_cd` and `rsp_msg` alone. It raises
  `stream_refused_by_broker` with the code. Before, it was reported as an unreadable message. A success code without a header confirms nothing.
- **`StreamTrade.executed_on` names the market of a Korean trade**, like `Trade.executed_on`. At Kiwoom it comes from `9081`. A trade of another
  market than the requested one, or an unknown value, ends the stream. At Meritz only the combined feed names a market. `1` and `2` are read as in
  its [trade lists](0053-trade-lists.md), where the publisher explains them. The feed's own page lists the field without a meaning,
  so another value gives `None` and does not end the stream. The KRX and NXT feeds have no such field. If one names the other market anyway, the stream ends.
- **A combined Kiwoom book has the `scope_description`** `KRX and NXT combined by the broker`.
- **`side`** is set for Kiwoom trades of every Korean market. The specification explains the sign for `0B` as a whole.
- **`side` of a Korean Meritz trade follows the observed values, not the specification.** `1` is a sell and `2` a buy. The specification says the
  opposite, but 955 of 958 trades that were matched with Kiwoom contradicted it, [in regular hours](../brokers/market-hours-2026-12-24.md#side-of-a-meritz-trade)
  and [in the after-market](../brokers/real-time-quotes-2026-12-23.md#side-of-a-meritz-trade). There Kiwoom's buys were also at the best ask. The maintainer
  decided this on 2026-12-24. `side_code` keeps the code as sent, and any other code gives no side.
  **Risk:** if Meritz changes its feed to match its documents, `side` is wrong until this table changes. The library cannot notice that.
- **The check before the subscription asks for the price on the same market.** A share that is not on NXT is refused there, and nothing connects.
  Meritz can still answer for a share without NXT trades that day.

## Not established

- Why the two brokers do not send the same number of trades. All three feeds [were read in market hours](../brokers/market-hours-2026-12-24.md)
  at both brokers.
- Streams that stay open for hours, and the minutes around the open and the close.
