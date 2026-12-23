# ADR 0050 — Tick bars, and minute bars at both brokers

Proposed 2026-12-23 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked for minute and tick bars at
Kiwoom and Meritz. Extends [ADR 0036](0036-kiwoom-minutes-listings-symbols.md), [ADR 0042](0042-us-quotes.md) and
[ADR 0047](0047-meritz-order-lookups-and-us-minutes.md). Everything here reads market data.

> **Changed by [ADR 0053](0053-trade-lists.md):** Meritz's single trades are no longer tick bars. `fetch_trades` reads them, and
> `fetch_tick_ohlcv` is Kiwoom only. Both and the minute bars also take NXT and the combined market.

## Evidence

- [Kiwoom-REST-API specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json),
  read 2026-12-23.
- [Meritz Open API portal](https://openapi.imeritz.com/) specification export, `generatedAt` 2026-12-22 17:59:01,
  SHA-256 `e973a21b287178a8d35aa2e45294a72c0575869050b45668edbf7f32ba32b6df`.
- [Reads of both servers on 2026-12-23](../brokers/minute-and-tick-reads-2026-12-23.md).

| Method | Venue | Kiwoom | Meritz |
| --- | --- | --- | --- |
| `fetch_minute_ohlcv` | KRX | ka10080 (ADR 0036) | **ohhts_kapi_005r**, `GET /market/v1/candles/minutes` |
| `fetch_minute_ohlcv` | US | **usa06011**, `POST /api/us/chart` | ohhts_eapi_005r (ADR 0047) |
| `fetch_tick_ohlcv` | KRX | **ka10079**, `POST /api/dostk/chart` | **ohhts_1002_001r**, `GET /market/v1/trades/ticks` |
| `fetch_tick_ohlcv` | US | **usa06010**, `POST /api/us/chart` | **ohhts_eapi_006r**, `GET /market/v1/overseas/trades/ticks` |

New routes are bold.

## Decision

- **One page of the newest bars**, oldest first, as before: 900 (KRX) and 100 (US) at Kiwoom, 40 at Meritz. No start
  time and no completeness is promised, and no further page is requested. The Kiwoom sizes were observed, not published.
- **`fetch_tick_ohlcv(symbol, ticks=1, limit=None, venue="KRX")`** returns `TickCandle` rows. Kiwoom takes 1, 3, 5, 10 and 30
  trades, the published KRX values. It publishes none for US ticks, and the server also answered 7 and 60. Only the
  published five are offered for both.
- **Meritz takes `ticks=1` only.** It lists single trades. Each becomes a bar whose four prices are the trade's price. The
  SDK does not build larger bars from one page, because the first and the last of them would be cut.
- **A Meritz trade has no date, so `timestamp` is `None`.** `time` holds the reported clock time in Seoul or New York. The
  page key looks like a date and time of the oldest row, but the publisher does not say so. It is not used.
- **The order of a page is kept.** Many trades share one second, and Kiwoom gives US times in whole minutes only.
- **Meritz KRX minute bars need the row's `date`.** It is not in the specification, but every observed row had it. A row
  without it refuses the page. Nothing fills in a day.
- **`timestamp` of a minute bar is its start** at both brokers. Meritz labels the end, so the length is taken off.
- **The bars themselves are not aligned.** A KRX one-minute bar at Kiwoom holds the seconds from its start up to the next
  minute. At Meritz it holds the seconds after its start up to and including the next minute. Bars of the two brokers with one
  `timestamp` can therefore differ, and nothing is moved between them.
- **Kiwoom US times are New York time**, including daylight saving time. `until_date` is a New York date, sent as `strt_dt`.
  As with daily bars, that field is the newest day of the page although it is called a start date. Later bars are
  dropped.
- `minutes` is 1, 3, 5, 10, 15, 30, 45 or 60 at Kiwoom, now also for US symbols. Meritz has no 45, as before.
- An empty Meritz page is an error, because an unknown symbol gets a success code and no rows.
- `adjustment` is `"adjusted"` at Kiwoom, where adjusted prices are requested, and `"unspecified"` at Meritz.
- **One invalid row refuses the page**, also when it is after `until_date` or outside `limit`. Unusual but valid values are
  returned as received. Invalid means:
  - a high below the low, a negative volume, or at Meritz a price of zero or less or no volume, which it documents as
    required. An open or close outside high and low is kept: Kiwoom has [sent one](../brokers/kiwoom-us-reads-2026-12-22.md)
    in a US daily bar.
  - a New York time that a clock change skips or repeats. It does not name one instant, and the SDK does not choose.
  - a Meritz KRX trade whose `exch_code`, session or board names another venue. The publisher leaves them blank for a
    KRX-only request.
  - a Meritz US trade whose `hour` and `korea_hour` are not 13 or 14 hours apart.
- **Meritz US answers need the exact code `0000`**, for every US quote. The publisher reports damaged codes for domestic
  quotes only, and [ADR 0037](0037-meritz-order-book.md) keeps that exception there.

## Consequences

`_minute.py` became `_bars.py`, which plans the KRX requests and decodes both venues. `capabilities()` has a row for
`fetch_tick_ohlcv` and a Meritz row for `fetch_minute_ohlcv`.

## Not established

- Whether the time of a Kiwoom tick bar is always that of its first trade.
- Prices around a split.
- Which venues and conditions each broker counts. US minute volumes differed between the two.
- Older pages, bars of several hours, and real-time trades are out of scope.
