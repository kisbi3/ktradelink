# Trade lists, and trades and bars by market · 2026-12-23

Authorized market-data reads for [ADR 0053](../decisions/0053-trade-lists.md) from one Windows machine: Kiwoom's paper server and Meritz's live
server. Korean markets were closed (after 20:00). New York was before its regular session, except at 23:38. Account details, keys, prices and raw
responses are not recorded.

| Time (KST) | SDK commit | Requests | Purpose |
| --- | --- | ---: | --- |
| 22:27 | `cc4181c7e52dbf9b769ac15d671d4aef7b626a10`, with a local script | 42 | Shape of the answers |
| 22:35 | `7cb07cf14bced5343b63b09a0a8dd48b4f4972dd` | about 60 | The finished methods, compared |
| 22:37 | `29a9debb0a40770476e115b0a0d990c338a278fd` | 20 | Meritz's market fields after a correction |
| 23:38 | `337343d29f91b0618441a288b34e3b90f4e13da7` | 6 and exchange lookups | US trades eight minutes after New York opened |

## Shape of the answers

| List | Rows per page | Time | Market | Total of the day | Mark |
| --- | ---: | --- | --- | --- | --- |
| Kiwoom ka10003 | 30 | seconds | `stex_tp` | yes | sign of the volume |
| Kiwoom ka10084 | 100 | seconds | `stex_tp` | yes | sign of the volume |
| Kiwoom usa20150 | 50 | whole minutes, New York | none | no | sign of the volume |
| Meritz KRX and NXT | 40 | seconds | blank for KRX, session and board for NXT | yes | none |
| Meritz combined | 40 | seconds | `exch_code`, session and board | yes | none |
| Meritz US | 40 | seconds, New York and Seoul | none | no | none |

- Every page was newest first and said that more exist. No list has a date.
- Kiwoom's trade lists do not repeat the requested code. Its bar lists do, with the suffix of the market.
- `stex_tp` was `KRX` or `NXT` in every row, never the third documented value `통합`.
- **005935, which is not on NXT:** Kiwoom's trade lists were empty. ka10079 and ka10080 sent one row of blanks, and ka10079 also a blank
  code. Meritz sent the success code `0000` and no rows, for trades and minute bars.
- Meritz sends a volume of zero for some US trades.
- **Meritz's session and board do not name the market.** In combined lists, KRX trades of the regular session had session `40` and board
  `G1`, those of its closing auction `30` and `G1`, and those after 16:00 `40` and `G4`. NXT trades had `42` and `G1`. The specification lists
  only `G4` for KRX. A first version checked the board and refused a page of 069500. Only `exch_code` is used now.
- A wrong US exchange or symbol was refused by Kiwoom with `return_code` 7 and marker 1903.

## The same trades at both brokers

- **005930 and 005935:** all 40 trades of each Meritz page were in Kiwoom's ka10084 and ka10079 lists with the same time, price and volume. This
  held for KRX, for NXT (005930 only) and for both combined.
- **60-minute bars** had the same start times in every market. Prices and volumes differed in some bars, as
  [explained for KRX](minute-and-tick-reads-2026-12-23.md#which-seconds-a-one-minute-krx-bar-holds). Whether NXT bars follow the same rule was not checked.
- **US:** Kiwoom gives whole minutes, so only price and volume can be compared. 34 of 40 trades of KO were in both lists. NVDA had none in common: its
  50 trades at Kiwoom covered less than a minute, and the two pages were read half a minute apart.

With the finished methods, on the same evening:

| Shares | Market | Trades at Meritz | Also at Kiwoom |
| --- | --- | ---: | ---: |
| 005930, 000660, 035720, 069500 | KRX | 160 | 160, with the same total of the day |
| 005930, 000660 | NXT | 80 | 80, with the same total of the day |
| 247540, 105560 | NXT | 80 | 80 |
| 005930, 000660, 035720, 247540, 105560, 0000D0 | combined | 240 | 240, on the same market |
| 069500 | combined | 40 | 0, see below |
| KO, BRK.B | US | 80 | 66 by price and volume |
| NVDA | US | 40 | 0, the pages were a minute apart |

- **069500 combined:** Meritz's list ended at 15:30:26. Its KRX list went on to 15:59:59, as both lists of Kiwoom did. So Meritz's combined list lacked
  the trades between 15:30 and 16:00. Whether this holds for other shares was not checked.
- **KO and BRK.B:** the 14 trades without a partner are as many as Meritz's trades with a volume of zero.
- 035720, 069500 and 0000D0 gave `()` for NXT at both brokers.
- **Five-minute bars** of 005930, 40 per market: every high and low was equal in KRX, NXT and combined. Opens were equal in 29 to 31, closes in 26 to 31
  and volumes in 1 to 5 bars.

## New York open

| Share | Trades at Meritz | Also at Kiwoom, by price and volume |
| --- | ---: | ---: |
| KO | 40 | 40 |
| BRK.B | 40 | 40 |
| NVDA | 40 | 19 |

NVDA traded so fast that the two pages, read about a second apart, overlap only in part. No Meritz trade had a volume of zero this time.

## Not checked

The regular session in Seoul, the minutes before a market opens, and the time after midnight.
