# ADR 0053 — Trades apart from tick bars, and the market of both

Proposed 2026-12-23 for [#17](https://github.com/kisbi3/ktradelink/issues/17). Changes [ADR 0050](0050-tick-bars-and-more-minutes.md), which
returned Meritz's list of single trades as tick bars. The maintainer pointed out that this is trade data and that Kiwoom should
have it too. Everything here reads market data.

## Evidence

- [Kiwoom-REST-API specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json),
  read 2026-12-23.
- [Meritz Open API specification](https://openapi.imeritz.com/api-spec/download/json), read 2026-12-23.
- [Reads of both servers on 2026-12-23](../brokers/trade-lists-2026-12-23.md).

## Decision

| Method | Shares | Kiwoom | Meritz |
| --- | --- | --- | --- |
| `fetch_trades` | Korea | **ka10084**, `POST /api/dostk/stkinfo` | ohhts_1002_001r, `GET /market/v1/trades/ticks` |
| `fetch_trades` | US | **usa20150**, `POST /api/us/mrkcond` | ohhts_eapi_006r, `GET /market/v1/overseas/trades/ticks` |
| `fetch_tick_ohlcv` | both | ka10079, usa06010, unchanged | **none**, `tick_route_not_enabled` |

New is bold. `fetch_tick_ohlcv` no longer works at Meritz, not even with `ticks=1`. Nothing was released with it.

- **`fetch_trades(symbol, limit=None, venue="KRX")`** returns `Trade` rows, oldest first: one page of the newest trades. That is 100 (Korea) or
  50 (US) at Kiwoom and 40 at Meritz. No further page is requested. The Kiwoom sizes were observed, not published.
- **ka10084 and not ka10003.** Both list the same trades. ka10003 gave 30 per page. ka10084 takes `tdy_pred=1` (today),
  `tic_min=0` (single trades) and a blank `tm` (now). Whether today's list is empty before the first trade of a day was not seen.
- **No timestamp.** Neither broker sends a date in these lists. `time` is the reported clock time. Today's date is not added.
- **The sign of a Kiwoom volume is `side_code`, not `side`.** The specification says that the number is signed and not what the sign means. The
  same sign is [documented for real-time trades](0051-real-time-quotes.md), and users can decide. Meritz's list has no mark.
- **`executed_on` is the market of a Korean trade.** With both markets combined, both brokers say it for each trade. A row that names
  another market than the requested one refuses the page. At Meritz only `exch_code` decides, as the publisher advises. Its session and
  board are not read, except that a session of `42`, documented as NXT, refuses a KRX page. The live server used a board
  that the specification does not list.
- **One invalid row refuses the page:** no time, a price of zero or none, no volume, or a negative total. A volume of zero is
  returned as received. Meritz sends it for some US trades.
- **Kiwoom's trade lists name no share.** Only the `api-id` and the single request on the connection bind the answer. If a code comes
  anyway, it must be the one that was sent, with its suffix.
- `통합` as the market of a trade is Kiwoom's value. Meritz's `exch_code` may be `1`, `2` or blank.

## The market of trades and bars

`fetch_trades`, `fetch_minute_ohlcv` and `fetch_tick_ohlcv` take the `venue` values of [ADR 0052](0052-one-extended-daily-bar.md):
`"KRX"`, `"NXT"` and `"BROKER_COMPOSITE"`, with the same `stk_cd` suffix and `mrkt_div_code`.

- Kiwoom's bars must repeat the code with its suffix. An NXT page without bars may leave it blank, as ka10079 does.
- **A share that is not on NXT gives `()` for `venue="NXT"`.** Kiwoom sends an empty list of trades, or one row of blanks instead of bars.
  Such a row counts only on NXT and with every field that a bar needs. Meritz sends a success code
  without rows. At Meritz a wrong code looks the same, so `()` does not prove that the code exists.
  For KRX and the combined market a page without rows from Meritz stays an error.
- `session="regular"` stays KRX only. [ADR 0055](0055-real-time-market-choice.md) gives the choice to `stream`. [ADR 0054](0054-quotes-of-each-market.md) adds the same choice to
  `fetch_ticker` and `fetch_order_book`.

## Consequences

The trade list is a third unit of `_bars.py`, and `_trades.py` decodes it. `_krx_markets.py` holds the names of the markets.
`TickCandle.timestamp` is never `None` now. A method that a broker lacks gives `minute_`, `tick_` or `trade_route_not_enabled` for US shares too.

## Not established

- What Kiwoom's sign means in these lists, and the `cntr_tm` of `273500` in the US example of the specification. Such a time is refused.
- The answers before the market opens, and after midnight.
- Older pages, yesterday's trades and lists by minute are out of scope.
