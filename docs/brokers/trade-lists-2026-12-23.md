# Trade lists, and trades and bars by market · 2026-12-23

Authorized market-data reads for [ADR 0053](../decisions/0053-trade-lists.md) from one Windows machine: Kiwoom's paper server and Meritz's live
server. Korean markets were closed (after 20:00), New York was before its regular session. Account details, keys, prices and raw
responses are not recorded.

| Time (KST) | SDK commit | Requests | Purpose |
| --- | --- | ---: | --- |
| 22:27 | `cc4181c7e52dbf9b769ac15d671d4aef7b626a10`, with a local script | 42 | Shape of the answers |
<!--RUN-->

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
- A wrong US exchange or symbol was refused by Kiwoom with `return_code` 7 and marker 1903.

## The same trades at both brokers

- **005930 and 005935:** all 40 trades of each Meritz page were in Kiwoom's ka10084 and ka10079 lists with the same time, price and volume. This
  held for KRX, for NXT (005930 only) and for both combined.
- **60-minute bars** had the same start times in every market. Prices and volumes differed in some bars, as
  [explained for KRX](minute-and-tick-reads-2026-12-23.md#which-seconds-a-one-minute-krx-bar-holds). Whether NXT bars follow the same rule was not checked.
- **US:** Kiwoom gives whole minutes, so only price and volume can be compared. 34 of 40 trades of KO were in both lists. NVDA had none in common: its
  50 trades at Kiwoom covered less than a minute, and the two pages were read half a minute apart.
<!--CHECK-->

## Not checked

The regular sessions in Seoul and New York, the minutes before a market opens, and the time after midnight.
