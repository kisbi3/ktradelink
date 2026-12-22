# US symbols and exchanges at six brokers · 2026-12-22

How each broker writes a US symbol and names its exchange, for `venue="US"` in
[ADR 0042](../decisions/0042-us-quotes.md). Lists were compared in memory and are not stored here.

## Sources

| Broker | Source | Evidence |
| --- | --- | --- |
| Kiwoom | `usa10098` (exchange of one symbol) and `usa10099` (listing) in the [pinned specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json) | Paper reads |
| Meritz | [Overseas symbol file](https://openapi.imeritz.com/stock-info/download/exst), retrieved 14:15 UTC, SHA-256 `9426f8a939cc196ca5cccc379d9dd6570de94d5a01959218d2ec49a849222be8` | Publisher file, live quotes |
| KIS | `nasmst`, `nysmst` and `amsmst` files named in [`overseas_stock_code.py`](https://github.com/koreainvestment/open-trading-api/blob/main/stocks_info/overseas_stock_code.py), retrieved 14:15 UTC, built 17:55 KST | Publisher files |
| Toss | [OpenAPI 1.2.32](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json), retrieved 14:16 UTC, SHA-256 `c5575957e7e6c898da2fb3c825f4f37498a56d5cc02636868844bfa7b58609a1` | Document |
| DB | [`ov_stock_quote/endpoints.py`](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/dbsec_sdk/apis/ov_stock_quote/endpoints.py) | Publisher SDK |
| LS | [TR guide export](https://openapi.ls-sec.co.kr/api/apis/public/tr-guides.json?download=true), retrieved 14:16 UTC, SHA-256 `bf3543ec3bdd6110112c6cdebdf1aa342b374373138f4004d5c05bb00c7061f6` | Document |

The three KIS files have SHA-256 `12c8f6d340a0af07…` (NASDAQ), `4dd714fbb3cc4732…` (NYSE) and
`99b7238bd24135dd…` (AMEX).

## The same share at each broker

| | Kiwoom | Meritz | KIS | Toss, DB, LS |
| --- | --- | --- | --- | --- |
| Class share | `BRKb`, but `BH.A`, `UHAL.B` | `BRK.B` | `BRK/B` | Not published |
| Preferred share | `ABR-D`, but `ALL_pb` | `ABR-D`, `ALL-B` | `ABR/D`, `ALL/B` | Not published |
| Preferred without a series letter | `X_p` form | `TFIN-` | `TFIN/` | Not published |
| Unit | `AAC.UN` | `AAC.UN` | `AAC/UN` | Not published |
| Other codes | `NVDA` | `NVDA` | `NVDA` | `AAPL` (Toss), `TSLA` (DB, LS) |

## The exchange at each broker

| | Field and values | SPY |
| --- | --- | --- |
| Kiwoom | `stex_tp`: `ND`, `NY`, `NA` | `NY` |
| Meritz | `mrkt_cls_code`: `OQ`, `NY`, `AX` | `AX` |
| KIS | File per exchange: `NAS`, `NYS`, `AMS` | `AMS` |
| DB | `InputCondMrktDivCode`: `FN`, `FY`, `FA` | Not published |
| LS | `exchcd`: `82` NASDAQ, `81` NYSE and AMEX together. `keysymbol` is `82TSLA` | `81` by that definition |
| Toss | Prices take the symbol only. The stock list has `NASDAQ`, `NYSE`, `AMEX`, `US_ETC` | Not published |

## Kiwoom and Meritz

Kiwoom's three paper listings (12,779 codes, 23:17 and 23:20 KST) against Meritz's file (12,776 codes):

| Kiwoom codes | Count |
| --- | ---: |
| Written alike | 12,685 |
| `BRKb` for `BRK.B` | 22 |
| `ALL_pb` for `ALL-B`, or `X_p` for `X-` | 58 |
| Only at Kiwoom | 14 |

- No converted code was also a Kiwoom code of its own, so the two rules are unambiguous in these lists.
- Eleven Meritz codes had no partner. The reason for these and for Kiwoom's 14 was not checked.
- **2,798 codes are NYSE at Kiwoom and AMEX at Meritz**, SPY among them. One code is NASDAQ at Kiwoom and AMEX at
  Meritz. All 2,034 AMEX codes of Kiwoom are AMEX at Meritz.
- The pairs were matched by code, not by company name.
- `usa10098` returned one row with the exchange for NVDA, SPY and `BRKb`, and an empty list with a success code
  for `BRK.B`, `brkb` and a made-up symbol.
- The listing API refused some requests with HTTP 429 at 5 s and 25 s spacing. Both requests 70 s apart worked.

## KIS and Meritz

- The two lists name the same exchange for every code they share. That is 12,335 codes written alike and
  441 that differ only in the separator.
- **Replacing `.` and `-` with `/` turns all 441 Meritz codes into a KIS code** with the same exchange and the
  same English name (first 15 characters). No two Meritz codes become one.
- The reverse needs a list: `BRK/B` is `BRK.B`, but `ABR/D` is `ABR-D`. KIS also has 18 codes with a
  separator that Meritz does not list.

## Rules for later brokers

- Look the exchange up at the broker that is asked. Never reuse another broker's answer.
- KIS: replace `.` and `-` with `/`. This follows from the lists. No KIS request was made.
- Toss: its pattern allows letters, digits, `.` and `-`, so KIS's `/` cannot be sent.
- DB and LS: the documents show plain tickers only. Ask for a class share before supporting one.
