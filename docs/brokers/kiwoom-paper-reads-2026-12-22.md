# Kiwoom paper reads · 2026-12-22 KST

First authorized reads against a broker gateway, recorded for
[#17](https://github.com/kisbi3/ktradelink/issues/17#issuecomment-7938898813).
One paper account, instrument 005930, `venue="KRX"`, regular session, origin
`https://mockapi.kiwoom.com`, SDK `6088cf82621b983ee1eee877ecf407010922db32`
with native contract 7 on Windows. Prices, account details, keys and raw
responses were not recorded.

| Read | Observed | Independent comparison |
| --- | --- | --- |
| Token | A paper key was accepted | None |
| ka10001 `fetch_ticker` | Two responses decoded | Open, high and low equal the same-day ka11081 bar. Not compared with the broker's screen |
| ka10004 `fetch_order_book` | Ten ordered levels on each side, not crossed | None |
| ka11081 `fetch_ohlcv`, adjusted, 2026-12-10 through 2026-12-22 | Nine bars, one per weekday | The maintainer found the closed 2026-12-21 open, high, low, close and volume equal to the broker's KRX daily chart |

## Refused token request

A live-environment key sent to the paper token route was refused. The operator
tool printed only the sanitized status `http=200 native=2[8030]`. That means
HTTP 200, a `return_code` of 2 and `[8030:` as the first marker in
`return_msg`. The tool prints a JSON integer and a numeric string alike and
ignores other fields, so the JSON type and the full envelope are unverified.
The [publisher catalog](auth-failures-2026-12-19.md) defines 8030 as a
live/paper mismatch.

The SDK now maps an integer 2 with that marker to `broker_environment_mismatch`,
in addition to the existing direct 8030 and 8031 codes. This is a conservative
rule tested offline, not a description of the response. A string `"2"`, a
non-empty token field or an unknown field still fails closed. If the gateway
sends one of those, the error stays `token_response_invalid_or_unverified`.

## What this does not establish

- Capability states stay `documented_candidate`. One account, instrument and
  session do not verify a method in general, and no live gateway was used.
- The volume match supports KRX-only daily data for that one bar. It does not
  establish the source of the ticker or the order book.
- Whether the gateway sent signed prices ([ADR 0031](../decisions/0031-kiwoom-quote-prices.md))
  or `return_code` 2 for other token failures is unknown.
- Some last and close values fell halfway between two quoted price levels.
  A KRX midpoint execution would explain that, but it is not established.
- Rate limits, empty book levels, saturated volume, continuation pages,
  halted instruments and out-of-session responses were not exercised.
- Redistribution rights are not covered. No account query or order was sent.
