# Minute and tick bars at Kiwoom and Meritz · 2026-12-23

Authorized market-data reads for [ADR 0050](../decisions/0050-tick-bars-and-more-minutes.md) from one Windows machine: Kiwoom's
paper server and Meritz's live server. Account details, keys, prices and raw responses are not recorded.

| Time (KST) | SDK commit | Requests | Purpose |
| --- | --- | ---: | --- |
| 15:24 | `72123037034839f70ede1d38a1b18cf6124ad6fb`, with a local script | 41 | Shape of the answers |
| 15:33 | `5b29b657ec570d2aaaff2e35397d178b23759d38` | 28 and exchange lookups | The finished methods, compared |
| 15:34 | the same, with a local script | 12 | Which seconds a one-minute bar holds |
| 16:38 | `6004148b9b54034522e990f1e8f01be17ef52d01` | 35 | Stricter row checks on real pages |
| 23:38 | `337343d29f91b0618441a288b34e3b90f4e13da7` | 15 and exchange lookups | US bars nine minutes after New York opened |

> The methods for single trades have changed since. See [trade lists](trade-lists-2026-12-23.md).

## Shape of the answers

- **Meritz KRX minute rows have a `date`** that the specification does not list. It was there for each length, and it
  changed with the day.
- **Meritz trades have no date.** KO trades on one page crossed midnight in New York.
- **Page sizes:** Kiwoom 900 (KRX) and 100 (US), Meritz 40. Every page said that more exist.
- **Labels.** Kiwoom's US five-minute bars had the volume of the five one-minute bars **starting** at their label in 7 of 7
  cases, and of those ending there in none. In New York time, not Korean time.
- **Kiwoom's 60-minute US bars start at half past.** Meritz's start on the hour.
- `strt_dt` 2026-12-15 gave bars up to 23:59 of that day in New York.
- Kiwoom answered undocumented sizes too: 7 for each API and 60 for US ticks. They are not offered.
- **Wrong exchange or symbol:** Kiwoom refused with `return_code` 7 and marker 1903. Meritz answered `0000` without rows.

## The finished methods, side by side

- **005930, single trades:** all 40 Meritz trades were in Kiwoom's list with the same time, price and volume.
- **005930, minute bars** at the same start, 38 pairs per length, the unfinished ends left out:

  | Length | Same high | Same low | Same open | Same close | Same volume |
  | --- | ---: | ---: | ---: | ---: | ---: |
  | 1 minute | 36 | 37 | 25 | 21 | 0 |
  | 5 minutes | 38 | 38 | 21 | 22 | 0 |
  | 60 minutes | 38 | 37 | 22 | 22 | 5 |

  Moved by one bar in either direction, at most 15 values of a kind agreed. The start times therefore match, and the next section explains the rest.

- **KO and NVDA, minute bars:** the same start fits best again, but volumes differ, often by much. Of 35 one-minute bars
  of KO, 10 were equal in every value. NVDA had none of 38. New York was closed, and Kiwoom's list has trades at prices with
  four decimals that Meritz's page did not show. The two do not count the same trades.
- **KO and NVDA, single trades** cannot be matched by time, because Kiwoom gives whole minutes.
- **10-trade bars** of 005930 held about the volume of the single trades over the same span.
- `venue="US"` found the exchange at both. The invented code 999999 was `data: NoBars` at Meritz.

## Which seconds a one-minute KRX bar holds

The volume of every closed one-minute bar was compared with the sum of the single trades of 005930, 000660, 035720 and
105560 before the close, for windows moved by -3 to +3 seconds. All 33 bars at each broker had one exact rule:

| Broker | Trades of a bar that starts at 09:05 | Bars equal |
| --- | --- | ---: |
| Kiwoom | 09:05:00 to 09:05:59 | 33 of 33 |
| Meritz | 09:05:01 to 09:06:00 | 33 of 33 |

A trade in the first second of a minute is therefore in different bars at the two brokers. The SDK keeps both as
reported. Longer bars and US bars were not checked this way.

## Stricter checks after the first review

Minute bars of 1 and 60 minutes and bars of 1 and, at Kiwoom, 10 trades were read for 005930, 035720, 069500, KO and NVDA.

- **34 of 35 pages were accepted.** No row had an open or close outside high and low, a zero price or a missing volume.
- One Kiwoom request got HTTP 429. It was the second one to the KRX tick route within a second. It was not sent again.

## New York open

At 09:39 New York time the newest 40 bars of each page were compared at the same start. Most of them are from before the opening, and the
last one was still growing.

| Share, length | Pairs | Same open | Same high | Same low | Same close | Same volume |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| KO, 1 minute | 40 | 31 | 32 | 36 | 30 | 26 |
| KO, 5 minutes | 39 | 34 | 27 | 33 | 30 | 32 |
| BRK.B, 1 minute | 40 | 38 | 39 | 40 | 37 | 31 |
| BRK.B, 5 minutes | 39 | 33 | 32 | 36 | 32 | 30 |
| NVDA, 1 minute | 40 | 2 | 28 | 36 | 4 | 1 |
| NVDA, 5 minutes | 40 | 11 | 34 | 33 | 10 | 6 |

- Moved by one bar, at most 9 values of a kind agreed. The start times match while New York is open too.
- KO and BRK.B agree far more often than NVDA. Which trades each broker leaves out or puts in the next bar was not checked.
- Kiwoom's page of 30-trade bars of KO reached the running minute. Two requests for one-trade bars were held back by the library's own
  spacing, because the script asked too soon. They were not sent.

## Not checked

US one-trade bars while New York is open, days around a daylight saving change, and splits.
