# Real-time trades and order books at Kiwoom and Meritz · 2026-12-23

Authorized market-data connections for [ADR 0051](../decisions/0051-real-time-quotes.md) from one Windows machine: Kiwoom's paper
server and Meritz's live server. No account or order feed was used. Keys, tokens, prices and raw messages are not recorded.

| Time (KST) | Code | Purpose |
| --- | --- | --- |
| 17:20 | local script | First contact with both servers |
| 17:23 | local script | Meritz again, one registration at a time |
| 17:26 | local script, 45 seconds, 2 symbols | Trades of both brokers side by side |
| 17:32 | local script, 100 seconds, 10 symbols | The same with more trades |
| 17:37 | `87b4e1abb7624231e3277fee1dee78938f81dc14` | `broker.stream()` itself, with one connection cut on purpose per KRX stream |
| 17:39 | local script, 10 KRX and 4 US symbols | How Kiwoom spells its numbers |
| 17:43 | `fa5ac9b4eedd40056b34f93908a6a8b0b8d74249` | `broker.stream()` at Kiwoom with six KRX symbols, then US |
| 17:49 | `0490e6cceb3b02bdbea83ddfa62bfd2d4c8bb6c9` | `broker.stream()` at both brokers with the asyncio connection |
| 18:16 | `601e034ac4980cdb1fa7b570c27811aac60cd611` | The same after the fixes of the independent review |
| 19:21 | `e4690d4da1211a02024f621ea27b1f3f8c599943` | The same after the second review |
| 19:39 | `8f6a7380bed04cc39192d8d9700c3976fdb9cf15` | The same after the third review |
| 20:04 | `08bea3d3dbc705b5231a8516a67514f23e99e6ef` | US only after the fourth review, both cut once on purpose |
| 20:20 | `91e53a6e727b4c2ef3ee3f47b276127970fc34df` | The same after the fifth review |
| 23:39 | `337343d29f91b0618441a288b34e3b90f4e13da7` | US only while New York was open, both cut once on purpose |

KRX was in its after-market until 20:00. New York was before its regular session, except in the last run.

## Kiwoom

- `wss://mockapi.kiwoom.com:10000/api/dostk/websocket` and `/api/us/websocket`, the addresses of the
  [published examples](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/tree/9234fda16a6631588e210a608cabf66186dc40ef/examples), accepted `LOGIN` and `REG` with `return_code` 0.
- `PING` came about every ten seconds and was sent back unchanged. The server closed nothing.
- `0B` and `0D` have a time and no date. `9081` was `KRX`, where the specification's example has `1`.
- `FE` has a New York date in `22` and whole minutes in `20` and `51020`. `FT` has a time only.
- After-market KRX trades came through `0B`.
- **A price can start with one blank where a sign would be**, in `0B` and `0D`: 3 of 53 trade prices and 67 book prices in 219
  books. The first version of the library refused them. The cause of a missing sign was not checked. Volumes and US messages had no blank.

## Meritz

- `wss://openapi.imeritz.com:29443/websocket` answered each registration with `rsp_cd` 00000. No `mac_address` was needed and no ping came.
- **Six registrations sent at once were all confirmed under the name of the last one, and no data followed.** Sent one by one, all worked.
- After-market KRX trades came through `ohhts_stck_cntg`. `ohhts_ovtp_cntg` was confirmed and stayed silent.
- US daytime trades and books had New York and Korean date and time to the second, and `dely_yn` 0.

## The library method

| Run | Kiwoom KRX | Kiwoom US | Meritz KRX | Meritz US |
| --- | --- | --- | --- | --- |
| 17:37 | failed on the blank | refused by the library's own spacing | worked, reconnected | worked |
| 17:43 | HTTP 429 in the symbol checks | worked | not run | not run |
| 17:49 | worked, reconnected | worked | worked, reconnected | worked |
| 18:16 | worked, reconnected | worked | worked, reconnected | worked |
| 19:21, 19:39 | worked, reconnected | worked | worked, reconnected | worked |
| 20:04, 20:20 | not run | worked, reconnected | not run | worked, reconnected |

- Each fault was fixed before the next run. In the KRX streams the script aborted the connection once. A `StreamGap` came, and Kiwoom's
  data continued after it.
- At 17:49 every book had ten levels on both sides: 208 at Kiwoom and 163 at Meritz. At 18:16 so had 255 at Kiwoom and 138 at Meritz.
  Another 8 US books at Kiwoom had ten bids and eight asks. No message was unreadable in either run.
- US trades and books at Meritz arrived 0.6 to 1.9 seconds after their own time. Kiwoom's US times are whole minutes, so nothing
  can be said there.
- **Kiwoom's `BRKb` (BRK.B) subscription works.** It sent nothing in the first two runs of 20 and 15 seconds, and 8 books at 18:16. At 20:04
  one trade of it came from each broker.
- **New York open, 23:39.** In 40 seconds with NVDA and BRK.B, Meritz sent 190 trades and 52 books, Kiwoom 511 trades and 60 books. Every book had
  ten levels on both sides, nothing was unreadable, and each stream reported its cut once. Meritz's data arrived 0.3 to
  1.9 seconds after its own time, marked as not delayed. Meritz sent far fewer NVDA trades, 164 against 479. They were not
  compared one by one, so the reason is unknown.

## Side of a Meritz trade

The [specification](https://openapi.imeritz.com/api-spec/download/json) generated on 2026-12-23 17:27:06 describes `cntg_cls_code` as `1` buy and `2` sell. Kiwoom's
sign of the volume says the opposite for the same trades, matched by symbol, second, price and volume:

| Run | Matched | Kiwoom `+` (buy) and Meritz `2` | Kiwoom `-` (sell) and Meritz `1` | As documented |
| --- | ---: | ---: | ---: | ---: |
| 17:26 | 15 | 5 | 10 | 0 |
| 17:32 | 85 | 57 | 28 | 0 |

In the second run all 62 trades with `+` were at Kiwoom's best ask, and 30 of the 31 with `-` at its best bid. That supports
Kiwoom's sign. All of this is after-market. [Regular hours](market-hours-2026-12-24.md#side-of-a-meritz-trade) gave the same picture.
