# KRX daily bars by market and session · 2026-12-23

Evidence for [ADR 0052](../decisions/0052-one-extended-daily-bar.md). Read-only market data from Windows, after 20:00 KST. No price is
recorded here.

## Published choices

| Broker | Choice | Publisher's text |
| --- | --- | --- |
| Kiwoom | [`ka10081`](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json) 주식일봉차트조회요청 | `stk_cd` is `039490` for KRX, `039490_NX` for NXT and `039490_AL` for SOR. The session is not stated. |
| Kiwoom | [`ka11081`](https://openapi.kiwoom.com/guide/apiGuideContents/07/ka11081) 주식일봉차트정규장조회요청 | The regular session |
| Meritz | [`ohhts_1002_003r`](https://openapi.imeritz.com/api-spec/download/json) | `mrkt_div_code` `J` KRX, `NJ` NXT, `TJ` both. `exch_use_yn` `Y` (default) regular close, `N` last trade up to about 20:00. For `J` and `NJ` both are said to give the same. |

Kiwoom's [paper trading page](https://openapi.kiwoom.com/intro/mockInvestInfo) says that orders and account reads there are KRX only, and
that quotes include NXT.

## Every choice, 20:48 KST

SDK `cc4181c7e52dbf9b769ac15d671d4aef7b626a10` with the path and query of one request replaced. 005930 and 247540, seven trading days from
2026-12-15 to 2026-12-23, all adjusted.

| Compared | Result |
| --- | --- |
| Kiwoom paper and live, `ka10081` for KRX, NXT, SOR | All 42 bars equal |
| Kiwoom `ka10081` KRX and Meritz `J` `N` | Equal, except the volume of 005930 on the current day |
| Kiwoom `ka10081` NXT and Meritz `NJ` | All 14 bars equal, with `Y` and with `N` |
| Kiwoom `ka10081` SOR and Meritz `TJ` `N` | All 14 bars equal |
| Meritz `TJ` `Y`, past days | The prices of `J` `Y` with the volume of `TJ` `N` |
| Meritz `J` `Y` and `J` `N` | **Different closes on all six past days** of both shares, the same volume. Equal on the current day |

## Regular session, 20:50 KST

005930, the same days.

- Kiwoom `ka11081`, paper and live, gave equal bars. Its prices of the six past days equal Meritz `J` `Y`. Its volume is smaller on
  every day.
- The library sent no `exch_use_yn` to Meritz until now, and got the `J` `Y` bars: regular prices with the volume of `J` `N`.
- On the current day Meritz `J` `Y` still had the prices of `J` `N`. So the regular prices appear some time later.

## The library after the change, 20:57 KST

`fetch_ohlcv(..., session="extended")` of SDK `fac0f6efefb84bd44998f45969ab2fc4c78f8c4c` at Kiwoom paper and Meritz live, up to 2026-12-23.

| Instrument | Bars, same dates | Days with other prices | Days with another volume |
| --- | --- | --- | --- |
| 005930 | 244 | 0 | 15: 14 up to 2026-10-08 and the current day |
| 247540 | 38 | 0 | 0 |
| 069500 | 38 | 0 | 1, the current day |
| 005935 | 38 | 0 | 1, the current day |
| 0000D0 | 38 | 19, all up to 2026-11-26 | the same 19 |

- Kiwoom live gave the 244 bars of paper. For 005930, 36 of 38 days had another close than the regular session.
- **0000D0 differs by the adjustment.** The unadjusted bars around 2026-11-26 are equal at both brokers. The adjusted prices differ by up to
  4 won, and Kiwoom adjusts the volume too while Meritz does not. The cause of the adjustment was not looked up. It may be a distribution of this ETF.
- **The volume of 005930 is short in Meritz's KRX bars.** 78 days from 2026-09-01, read at 21:03 KST with each market. Both brokers had the
  same NXT and the same combined volume on every day. At Kiwoom KRX and NXT add up to the combined volume every day. At Meritz they do
  not on 15 days, and its KRX volume is short by exactly the difference between the brokers: every trading day from 2026-09-16 to 2026-10-08
  and the current day.
- A public chart had Kiwoom's volume on the 14 past days and Meritz's on the current day, so a part of the current day's volume
  probably arrives later. The missing part was never larger than the trades after the regular session. What it consists of is unknown.
