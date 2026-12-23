# ADR 0047 — Meritz order lookups and US minute bars

Proposed 2026-12-23 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked for both.
Extends [ADR 0036](0036-kiwoom-minutes-listings-symbols.md), [ADR 0042](0042-us-quotes.md) and
[ADR 0046](0046-meritz-us-account-reads.md). Everything here is a `GET`. No order method is added for Meritz.

## Evidence

[Meritz Open API portal](https://openapi.imeritz.com/) specification export, `generatedAt` 2026-12-22 17:59:01,
SHA-256 `e973a21b287178a8d35aa2e45294a72c0575869050b45668edbf7f32ba32b6df`.

| Method | API | Request |
| --- | --- | --- |
| `fetch_open_orders`, `fetch_fills` | obtrs_comn_615r | `GET /trading/v1/orders/history` with `oder_date`, `deal_cls_code=0`, `cntg_cls_code`, `sort_stnd_code=2` and an optional `iscd` |
| the same with `venue="US"` | obtro_oder_103r | `GET /trading/v1/overseas/orders/today` with `cntg_cls_code`, `seln_byov_clcd=0` |
| `fetch_minute_ohlcv` with a US venue | ohhts_eapi_005r | `GET /market/v1/overseas/candles/minutes` with `hour_cls_code` in seconds |

`cntg_cls_code` is `2` for orders with shares left and `1` for orders with filled shares.

## Decision: order lookups

- **Today only.** The KRX request takes one day. It is the current date in Korea when the call is made, and it is part of
  the checked request. The US route has no date and lists the broker's current day.
- **One row per order.** `Fill.quantity` is the total filled so far. The publisher does not say how the price of
  several executions is reported, so it is passed on as received.
- **Codes become the publisher's names**, such as `지정가` or `접수`. An unlisted code is shown as received. `side` is set
  from the buy and sell code alone; `side_label` adds `정정` or `취소`.
- **Order numbers** are JSON integers of up to 11 digits and become text. Zero in `orgl_oder_no` means none.
- **Dollar orders only.** `today` also lists other countries. Rows whose market is not `01` (US) are left out, and a
  row without a market refuses the list.
- **More than one page** (30 KRX rows) raises `IncompleteAccountData`. A partial list is never returned.
- The opt-ins, status codes and privacy rules of ADR 0038 apply.

## Decision: US minute bars

- **1, 3, 5, 10, 15, 30 and 60 minutes**, at most the newest 40 bars, which is one page. A longer
  answer is cut to the newest 40. `until_date` is refused: the route has no such field.
- **`timestamp` is the start of the bar.** The server labels the end, in Korean time. Kiwoom labels the start. The length
  is taken off so that both mean the same. The specification does not say which one the label is; see below.
- **No 45-minute bars.** The live page had two bars with one label.
- **An answer without bars is an error**, because a wrong exchange or symbol gets a success code and no rows.
- **`adjustment` is `"unspecified"`.** The publisher does not say whether these prices are adjusted.
- KRX minute bars stay closed at Meritz: their published rows have a time and no date. Superseded by
  [ADR 0050](0050-tick-bars-and-more-minutes.md): the live rows carry a date.

## Live observation

On 2026-12-23 at 02:04 KST, with New York open, twelve minute requests for KO, NVDA and an invented symbol were sent by a
local script at `84a030be2ca6d8ba74ec3eaa2a0664af90c9f98c`, before this code existed.

- Every page had 40 rows and `tr_cont` 1. The newest label was later than the clock for each length, so that bar was
  unfinished.
- Four closed five-minute bars each had the volume of the five one-minute bars **ending** at their label, and none
  had the volume of the five starting there.
- The 30-minute page had one gap of an hour. Bars from outside the regular session were included.
- NVDA asked as NYSE, and the invented symbol, both got `0000` and no rows.

The finished method was then run once at `de39c15928eb1d4e1cf42376c37e1692293e6268`, on 2026-12-23 at 12:18 KST with
New York closed. KO in 1, 5 and 60 minutes and BRK.B in 5 minutes each gave 40 bars in order, on the grid of their
length. The invented symbol was `us_symbol_not_found`.

- The newest one-minute bar of KO started at 12:02 KST, which is 22:02 in New York. Bars therefore also come from
  trading during the Korean day, and `venue` does not tell them apart.
- No five-minute bar had all five of its one-minute bars on the page, so the volumes could not be compared again.

## Not established

- The KRX order lookups have been tested with synthetic answers only. The US ones have read [two real orders](../brokers/meritz-orders-2026-12-24.md), without a fill.
- Whether a refused or cancelled order can have shares left, and when the US "today" ends.
- How minutes without a trade are reported, and labels around daylight saving changes.
- Further pages of minute bars and orders of earlier days are out of scope.
