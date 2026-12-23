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
  4 won, and Kiwoom adjusted the volume there while Meritz did not. The cause of the adjustment was not looked up. It may be a distribution of this ETF.
- **The volume of 005930 is short in Meritz's KRX bars.** 78 days from 2026-09-01, read at 21:03 KST with each market. Both brokers had the
  same NXT and the same combined volume on every day. At Kiwoom KRX and NXT add up to the combined volume every day. At Meritz they do
  not on 15 days, and its KRX volume is short by exactly the difference between the brokers: every trading day from 2026-09-16 to 2026-10-08
  and the current day.
- A public chart had Kiwoom's volume on the 14 past days and Meritz's on the current day, so a part of the current day's volume
  probably arrives later. The missing part was never larger than the trades after the regular session. What it consists of is unknown.
- **No publisher text explains it.** Meritz's specification of 2026-12-23 defines `acml_vol` only as all shares traded since the open.
  The timing may matter: KRX [started its after-market on 2026-09-14](https://www.samsungpop.com/ux/kor/customer/notice/notice/noticeViewContent.do?MenuSeqNo=24420),
  16:00 to 20:00, two days before the first short day. That does not explain 069500, because
  [ETFs are not traded there](https://newstomato.com/ReadNews.aspx?no=1313123). Both pages were found on 2026-12-23.

## The market choice, 21:29 and 21:31 KST

`venue="KRX"`, `"NXT"` and `"BROKER_COMPOSITE"` at Kiwoom paper and Meritz live, SDK `9dec9097374fc157755531e11bc49ce5ad55d373` and
`bca986e557056eb8f6a8faf608c9f9aa0133e2d7`. 78 days from 2026-09-01, for 005930 also 244 days. Both brokers had the same dates everywhere.

| Instrument | Adjusted prices that differ | Unadjusted, combined | Unadjusted, KRX |
| --- | --- | --- | --- |
| 005930 | none, in all three markets | not read | not read |
| 247540 | 2 days, up to 2026-09-02 | **all equal** | volume on 3 days from 2026-09-18 to 2026-10-06 |
| 069500 | 38 days, up to 2026-10-28 | **all equal** | volume on 15 days from 2026-09-16 |
| 005935 | none | adjusted bars all equal | volume on 15 days from 2026-09-16 |

- **Only the adjustment and Meritz's KRX volume differ.** Unadjusted prices were equal on every day. The unadjusted requests replaced
  one field of the library's request, which offers adjusted bars only.
- For 005930, NXT and combined bars were equal in every value on 244 days.
- **005935 and 069500 have no NXT bars.** Kiwoom answered with a success code and one row of empty strings, now read as no bar. Meritz
  refused with `IGW50002`, although its specification says that it sends an empty list. It uses the same code for other wrong
  input, so the library reports the refusal.
