# ADR 0036 — Kiwoom minute bars, listings and letter symbols

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17).

## Evidence

- [Kiwoom-REST-API specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json)
  for ka10080 (`/api/dostk/chart`) and ka10099 (`/api/dostk/stkinfo`), read 2026-12-22.
- [Paper reads at 16:48 KST](../brokers/kiwoom-paper-reads-2026-12-22.md#response-shapes-1648-kst)
  that recorded response shapes before this implementation.

## Minute bars

`fetch_minute_ohlcv(symbol, minutes=1, until_date=None, limit=None)` returns `MinuteCandle` rows.

- It reads one page, sorted from oldest to newest. The observed page had 900 rows
  and more pages existed. The method promises no start time and no completeness.
- `until_date` also bounds the result. Bars after that Korean date are dropped before `limit`
  is applied, whatever the page contained.
- It is separate from `fetch_ohlcv`, whose daily contract proves its coverage. This one cannot.
- `timestamp` is `cntr_tm` read as Korean time. The observed labels looked like bar
  starts. The publisher does not say.
- Rows after the regular session are kept. Their total exceeded the regular daily
  volume on the one day compared, so they include other trading. The venue of
  those rows is unknown. `venue` names the requested code, not a proven source.
- Minutes without a trade are not filled in, and an unfinished newest bar is not
  marked. Adjusted prices are requested (`upd_stkpc_tp=1`).
- One invalid row rejects the page.

## Listings

`load_markets(market="KOSPI" | "KOSDAQ")` now also works for Kiwoom, live and paper, with the
existing 24-hour cache.

- `Market.security_type`, `is_common_share` and `isin` can be `None` for Kiwoom only. ka10099
  has no ISIN or common-share flag. The type is set only where `marketCode` names a
  product: 8 ETF, 60, 70 and 90 ETN, 6 REIT, 2 infrastructure fund. Codes 0 and 10
  mix common shares, preferred shares and foreign companies.
- `type_label` keeps `marketName` and `status_label` keeps `auditInfo`.
- A continuation page raises `IncompleteMarketData`. An invalid or repeated code
  rejects the list.
- The KOSPI answer was 814,380 bytes. The SDK's response cap is 1,048,576. A list that
  outgrows it fails instead of being cut.

## Letter symbols

Kiwoom requests now accept the full `[0-9A-Z]{6}` grammar. This replaces decision
item 4 of [ADR 0016](0016-krx-symbol-grammar.md) for Kiwoom. LS stays digit-only. The native
daily decoder follows the same grammar. The contract version stays at 7, so an older build
still rejects daily bars for such a code with `symbol: CoreValidation` until it is rebuilt.

The two paper lists contained 456 codes with letters. One of them was read successfully through
ka10001 and ka10004, and the ticker echoed it. Daily and minute bars, account requests
and the live gateway were not tested with such a code.
