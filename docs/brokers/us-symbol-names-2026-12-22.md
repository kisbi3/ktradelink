# US symbols and exchanges at six brokers · 2026-12-22

How each broker writes a US symbol and names its exchange, for `venue="US"` in
[ADR 0042](../decisions/0042-us-quotes.md). Lists are not stored here. The comparison ran
in memory and on the maintainer's PC. No account was read and no order was sent.

## Sources

| Broker | Source | Evidence |
| --- | --- | --- |
| Kiwoom | `usa10098` (exchange of one symbol) and `usa10099` (listing) in the [pinned specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json) | Paper reads |
| Meritz | [Overseas symbol file](https://openapi.imeritz.com/stock-info/download/exst), retrieved 14:15 UTC, SHA-256 `9426f8a939cc196ca5cccc379d9dd6570de94d5a01959218d2ec49a849222be8` | Publisher file, live quotes |
| KIS | `nasmst`, `nysmst` and `amsmst` files named in [`overseas_stock_code.py`](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/stocks_info/overseas_stock_code.py), retrieved 14:15 UTC, built 17:55 KST | Publisher files |
| Toss | [OpenAPI 1.2.32](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json), retrieved 14:16 UTC, SHA-256 `c5575957e7e6c898da2fb3c825f4f37498a56d5cc02636868844bfa7b58609a1` | Document |
| DB | [`ov_stock_quote/endpoints.py`](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/dbsec_sdk/apis/ov_stock_quote/endpoints.py) and [API pages](https://openapi.dbsec.co.kr/apiservice), retrieved 14:39 UTC | Publisher SDK, document |
| LS | [TR guide export](https://openapi.ls-sec.co.kr/api/apis/public/tr-guides.json?download=true), retrieved 14:16 UTC, SHA-256 `bf3543ec3bdd6110112c6cdebdf1aa342b374373138f4004d5c05bb00c7061f6`, and [API pages](https://openapi.ls-sec.co.kr/apiservice), retrieved 14:38 UTC | Document |
| US reference | Nasdaq Trader's [`nasdaqlisted.txt`](https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt), [`otherlisted.txt`](https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt) and [symbol conventions](https://www.nasdaqtrader.com/Trader.aspx?id=CQSsymbolconvention), retrieved 14:29 UTC | Exchange directory |

The three KIS files have SHA-256 `12c8f6d340a0af07…` (NASDAQ), `4dd714fbb3cc4732…` (NYSE) and
`99b7238bd24135dd…` (AMEX).

## The same share at each broker

| | Kiwoom | Meritz | KIS | Toss, DB, LS |
| --- | --- | --- | --- | --- |
| Class share | `BRKb`, but `BH.A`, `UHAL.B` | `BRK.B` | `BRK/B` | Not published |
| Preferred share (some are listed debt) | `ABR-D`, but `ALL_pb` | `ABR-D`, `ALL-B` | `ABR/D`, `ALL/B` | Not published |
| Preferred without a series letter | `X_p` form | `TFIN-` | `TFIN/` | Not published |
| NYSE unit | `AAC.UN` | `AAC.UN` | `AAC/UN` | Not published |
| NYSE warrant or right | Missing | Missing | Missing | Not published |
| Other codes | `NVDA` | `NVDA` | `NVDA` | `AAPL` (Toss), `TSLA`, Nasdaq unit `AACIU` (DB), `TSLA`, Nasdaq unit `AACBU` and warrant `ACONW` (LS) |

## The exchange at each broker

| | Field and values | SPY |
| --- | --- | --- |
| Kiwoom | `stex_tp`: `ND`, `NY`, `NA` | `NY` |
| Meritz | `mrkt_cls_code`: `OQ`, `NY`, `AX` | `AX` |
| KIS | Files, and `EXCD` for quotes: `NAS`, `NYS`, `AMS`. `OVRS_EXCG_CD` for orders: `NASD`, `NYSE`, `AMEX` | `AMS` |
| DB | `InputCondMrktDivCode`: `FN`, `FY`, `FA`. The stock list takes `NA`, `NY`, `AM` | Not published. The Arca ETF SOXS is shown as AMEX |
| LS | `exchcd` for quotes: `82` NASDAQ, `81` "뉴욕/아멕스". `keysymbol` is `82TSLA`. `OrdMktCode` for orders names only "뉴욕거래소" for `81` | Not published. The Arca ETF SOXL is `81SOXL` |
| Toss | Quotes take the symbol only. `/api/v1/stocks` returns a `market` | Not published |

## Kiwoom and Meritz

Kiwoom's three paper listings (12,779 codes, read twice, last at 23:34 KST) against Meritz's file (12,776 codes):

| Kiwoom codes | Count |
| --- | ---: |
| Written alike | 12,685 |
| `BRKb` for `BRK.B` | 22 |
| `ALL_pb` for `ALL-B`, or `X_p` for `X-` | 58 |
| Only at Kiwoom | 14 |

- No converted code was also a Kiwoom code of its own, so the two rules are unambiguous in these lists.
- **Names:** of 12,765 pairs, 8,488 have equal English names and 4,270 have one that Kiwoom or Meritz cut short. The other seven
  are RH (equal, but too short for the check), FFM (abbreviated), and DIVZ, IDVZ, NIVF, SEPQ and SRV, whose names differ.
  They look like renamed securities. For DIVZ and SEPQ, Meritz has the name in the US directory.
- **Daily bars of the 80 converted codes:** 79 were equal at both brokers on every closed day compared, about 15 each. The
  request for `AKOa` was refused by the SDK's own pace, so that pair was not compared. DIVZ was equal too.
- **SEPQ should not be mixed.** Kiwoom returned 15 days and Meritz one, and the shared day differed.
- **The 14 codes only at Kiwoom are absent from the US directory:** ADSEW, BOLD, CHMI, CHMI-A, CHMI-B, CRIS, GLCR,
  HBIT, LAWR, LRE, MKTX, PCHI, TUG and XPON. Kiwoom still listed them. XPON has the company name of ENGY.
- **The 11 codes only at Meritz are all in the US directory:** AATD, ANGG, ANGV, DQDE, EGGZ, ENGY, MITT-D, MITT-E,
  NTZ, TMSD and TMUN.
- **2,798 codes are NYSE at Kiwoom and AMEX at Meritz**, SPY among them. The US directory puts 2,801 securities on
  NYSE Arca, so Kiwoom probably files Arca under NYSE. SEPQ is NASDAQ at Kiwoom, and AMEX at Meritz (Arca in the
  directory). All 2,034 AMEX codes of Kiwoom are AMEX at Meritz.
- `usa10098` returned one row with the exchange for NVDA, SPY and `BRKb`, and an empty list with a success code
  for `BRK.B`, `brkb` and a made-up symbol.
- The listing API refused some requests with HTTP 429 at 5 s and 25 s spacing. Requests 70 s apart worked.

## KIS and Meritz

- The two lists name the same exchange for every code they share. That is 12,335 codes written alike and
  441 that differ only in the separator.
- **Replacing `.` and `-` with `/` turns all 441 Meritz codes into a KIS code** with the same exchange. No two
  Meritz codes become one. English and Korean names are equal for all 12,776 codes, so the two files
  probably come from one source and do not confirm each other.
- The reverse needs a list: `BRK/B` is `BRK.B`, but `ABR/D` is `ABR-D`.
- KIS has 243 codes that Meritz does not list, 18 of them with a separator. None is in the US directory.

## Against the US directory

12,773 of Meritz's 12,776 codes were matched to the directory by code, name and exchange.

- **No live code was a different security.** One label is wrong at both KIS and Meritz: LKSPR is called common stock and is
  a right. Three codes were not in the directory: AFNXU, IDIAU and NIAAU.
- No exchange contradicts the directory. AMEX at KIS and Meritz covers NYSE Arca (2,801), Cboe BZX (1,710), NYSE
  American (293) and 32 with the code `F`, which was not identified.
- The directory writes a class share `BRK.B`, a preferred share `ABR$D` and a unit `AAC.U`.
- **Missing at KIS, Meritz and Kiwoom:** all 75 NYSE and American warrants and rights, about 300 of 349 Nasdaq warrants and
  100 of 101 Nasdaq rights.

## Rules for the other four brokers

Applied in [ADR 0043](../decisions/0043-us-quotes-four-brokers.md).

- Look the exchange up at the broker that is asked. Never reuse another broker's answer.
- KIS: replace `.` and `-` with `/`, but only for a code spelled as in Meritz's list. The slash does not say what kind of
  share it is: `AGM.A` is a class share and `AGM-A` does not exist, yet both become `AGM/A`. Check the name or
  a list. `/U`, `/W` and `/R` at KIS are series letters, not units, warrants or rights. No KIS request was made.
- **Never drop the separator.** 31 codes would become another listed ticker: `MET-A` would be `META`.
- A code can be reused or renamed. Brokers keep some retired codes, so a listing alone does not prove that a
  symbol trades.
- Toss: the documented pattern allows letters, digits, `.` and `-`, so KIS's `/` is ruled out where it is stated. Its
  stock lookup (`/api/v1/stocks`, key needed) can show the spelling and the market.
- DB and LS: no document shows a NYSE class share, preferred share or unit. Each has a stock list that needs a key:
  `FSTKCODES` at DB and `g3190` at LS. Read the spelling there before supporting one.
- LS: the documents do not say how an AMEX or Arca security is ordered.
