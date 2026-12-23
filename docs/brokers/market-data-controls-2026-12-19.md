# Market data controls and source checks, 2026-12-19 KST

Public documentation only. No broker API calls, credentials, captured data or
rights assumptions. The [previous rate ledger](rate-limit-error-evidence-2026-11-05.md)
records the evidence classes and conflicting observations. These intervals
are optional **SDK policies** for one client, never guarantees of app-wide
quota, entitlement or gateway acceptance.

| Broker | Data spacing | Token spacing | Basis and limitations |
| --- | ---: | ---: | --- |
| KIS | 56 ms live, 1,000 ms paper | 60 s | K27 notice for reads, README reissue note for tokens. |
| Kiwoom REST | 334 ms across reads | 1 s | Shared conservative read interval across the three TRs below. No inferred aggregate quota. US routes added on 2026-12-22: 1,200 ms for ticker with book and 1,200 ms for charts ([ADR 0042](../decisions/0042-us-quotes.md)). US account reads and US orders have 1,200 ms each ([ADR 0045](../decisions/0045-kiwoom-us-paper-orders.md)). |
| LS | 100 ms | 1 s | t1102 lists 10 TPS. No inferred app quota. |
| DB | 200 ms for PRICE, 334 ms for HOGA | 60 s | Publisher SDK lists 5 TPS PRICE, 3 TPS HOGA and 1 TPM token issuance. Temporary reductions remain possible. |
| Toss | 67 ms for MARKET_DATA | 200 ms | Client × group ceilings 15/s and 5/s. Limits can change. |
| Meritz | blocked | blocked | No enabled public connection. |

US routes of KIS, LS, DB and Toss, added on 2026-12-22, are in
[their own record](us-quotes-four-brokers-2026-12-22.md#published-limits-and-local-pace).

**KIS correction, 2026-12-19 KST.** The publisher helper sleeps 50/500 ms.
The [portal record K27](paper-environment-evidence-2026-11-05.md#L229-L243)
cites a newer policy than the older 20/2 figures, dated 2026-04-20 in the
[notice title](https://apiportal.koreainvestment.com/api/forums/10000000-0000-0011-0000-000000000001/posts/d0d1a83f-6f8d-4437-9700-6d26702fd989).
Use ceil(1000/18) and ceil(1000/1) ms respectively. The notice request
returned HTTP 503 on recheck. These intervals use the archived observation
and cannot confirm current limits. Keep token spacing separate. Account-wide
traffic, new-customer and temporary restrictions may require more spacing.

**Kiwoom recheck, 2026-12-19 KST.** The TR call limit field on each public
guide gave the following individual rates. No immutable revision was shown.
HTML hashes cover those particular responses, including dynamic page content.

| TR | Calls per second | SHA-256 |
| --- | ---: | --- |
| [ka10001](https://openapi.kiwoom.com/guide/apiGuideContents/01/ka10001) | 5 | `3abed3b8483bb3140ab771201f1160b643e7cb4269f0113060ddbf0f07896ebd` |
| [ka10004](https://openapi.kiwoom.com/m/guide/apiguide/02/ka10004) | 3 | `d07d438225afae4cd103b7bd0019a6def774b65ad40b4b81d8aff33d5dffbdfc` |
| [ka11081](https://openapi.kiwoom.com/m/guide/apiguide/07/ka11081) | 3 | `96369b8e1875e8f3e79c27f301069811d2056ecd087987bc52e5c3e21829a1a3` |

The [earlier daily observation](daily-regular-ohlcv-2026-12-12.md) still
agrees on ka11081. Keep a single 334 ms interval for a client across all
three paths. No environment-specific quota or entitlement is inferred.

One-second token intervals for Kiwoom and LS are local backpressure
choices only. Reusing a token costs no issuance slot. No automatic retry,
sleep, token persistence or cross-client coordination. A rejected reservation
never writes that request. Earlier token stages may have succeeded. A slot
already reserved stays charged after ambiguous writes and late rejections.

## Publisher pins

- [KIS helper](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/kis_auth.py)
  blob `0e722d6f3253033efe3cf2b99845397b2b329655` and
  [README](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/README.md)
  blob `182887151f1fb07e5789a029292ac3e43d3ba9bd` match the earlier ledger.
- [Kiwoom client](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/core/client.py)
  blob `52d915c9e2f38f21885efbc428d3b50593a452c9`. No new numeric quota inferred.
- [LS public TR guide](https://openapi.ls-sec.co.kr/api/apis/public/tr-guides.json?download=true)
  version `20261202071727420`, SHA-256 `bf3543ec3bdd6110112c6cdebdf1aa342b374373138f4004d5c05bb00c7061f6`.
- [DB SDK endpoints](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/dbsec_sdk/apis/kr_stock_quote/endpoints.py)
  blob `5930af396f4a74ff04c7e780fcec87660399bec3`.
  The [rate table](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/docs/errors_and_rate_limits.md#L211)
  (blob `889d4557b9a60d7965eca02673455ec4373c43e9`) and
  [authentication helper](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/dbsec_sdk/auth.py#L56)
  (blob `b83addb2b8007ae12946eab1ae0395ceb3eca7de`) agree on one token
  request per minute. With pacing enabled, a client reserves the full
  minute even for an ambiguous token write. No revocation is sent.
- Toss [overview](https://openapi.tossinvest.com/openapi-docs/overview.md)
  SHA-256 `03e3c3c39fb7ff0908db80aa9abd2eef5f83cd083388360a522c7c5b4a2e6d98`,
  [OpenAPI 1.2.32](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json)
  SHA-256 `c5575957e7e6c898da2fb3c825f4f37498a56d5cc02636868844bfa7b58609a1`,
  [FAQ](https://openapi.tossinvest.com/openapi-docs/faq.md)
  SHA-256 `7d89e347d0af66deed456b53c3fc0de50b594327a7ccfdc83ac37770e032c969`.

## Listing contract

Toss OpenAPI 1.2.32 (above), GET /api/v1/stocks/all. Request exactly one
board (KOSPI or KOSDAQ) with status ACTIVE. STOCK_ALL is a separate 1/s
group. The guide describes one page ordered by symbol, daily updates and
broker-available listings only. The board and status are request context.
No board or status field is guaranteed on ListedStock. Require symbol, name,
securityType, isCommonShare and isinCode, unchanged. The SDK rejects unknown
security types, noncanonical codes, malformed ISIN shapes, duplicate keys or
symbols and unordered rows. ISIN checks are structural only. The 1 MiB limit
is unchanged. An empty result array is distinct from a missing result.
No implied permissions, cross-broker coverage, complete exchange directory or
verification of eligibility, split-adjustment, trading status or quote venue.

## Five- and ten-rank books

- DB SDK endpoints above and [HOGA field table](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/examples/kr_stock_quote/kr_stock_inquire_orderbook.py)
  blob `689b7489553db4af21af59e66521e2fd517c0f9f`. POST
  /api/v1/quote/kr-stock/inquiry/orderbook with In.InputCondMrktDivCode
  J and In.InputIscd1 bare code. First page cont_yn N and empty cont_key.
  HOGA 3 TPS gets a separate 334 ms slot. Require DB success string 00000
  per the [status ledger](rate-limit-error-evidence-2026-11-05.md).
  Out.Askp1–5, Bidp1–5 and corresponding AskpRsqn/BidpRsqn strings.
  No guaranteed echo, response venue or absolute time. No sixth rank.
- [Meritz REST export](https://openapi.imeritz.com/api-spec/download/json)
  generated `2026-12-19 11:45:54`, SHA-256
  `39f2309b5a4b6d557debb22a2d6c2e80afa77eeb86987a0fd48e85f5a1dd011f`.
  ohhts_1001_005r, GET /market/v1/orderbook, J KRX context, rsp_cd 0000.
  Require data.shrn_iscd exactly equal to the requested code even on
  success. Numeric askp/bidp (no suffix on rank one), then suffixes 2–10.
  askp_rsqn and bidp_rsqn carry suffixes 1–10. prpr_hour has no date.
  Offline only. No device information or change to the authentication gate.
- Library subset for both: unsigned prices, integral sizes, no rank skipping,
  full validation before truncation. Unknown zero-price semantics still fail.

## Toss composite depth

OpenAPI 1.2.32 and FAQ above, GET /api/v1/orderbook with singular symbol,
MARKET_DATA shared with ticker. The domestic book is aggregated by price
across KRX and NXT. No exchange selection, no guaranteed symbol echo and no
fixed rank count. Require result.currency KRW, asks ascending and bids
descending, each with string price and volume. Both arrays are mandatory.
Preserve locked, crossed and one-sided books. The explicit 1–10 limit is
a local cap, with no padding, and None returns the entire validated snapshot.
Optional timestamp is the last update, parsed only for explicit +09:00 or Z
at seconds through millisecond precision. Missing or null stays unset.
Fractional quantities, negative prices, duplicate levels and ambiguous
result/error envelopes fail. No synthesis of timestamps or venue.

## Private daily observations

Input to all three decoders is a single caller-supplied synthetic HTTP 200
page plus explicit domestic symbol, venue and adjustment selector. Missing
or contradictory source envelopes fail. Validate all dates, OHLC bounds
and volume, reject duplicates, return oldest first. No request construction,
unverified regular-session labels, pagination, completeness or close finality.

- [KIS FHKST03010100](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_itemchartprice/inquire_daily_itemchartprice.py)
  blob `77f0eac28baba0c55a87ad05cc2aba67c12b73f6` and
  [column mapping](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_itemchartprice/chk_inquire_daily_itemchartprice.py)
  blob `e6ea734d0a938069a3bf58f3c530717564fcef2f`. D, J, literal
  FID_ORG_ADJ_PRC 0 or 1. Require rt_cd string 0, matching
  output1.stck_shrn_iscd and at most 100 output2 rows. stck_bsop_date,
  stck_oprc, stck_hgpr, stck_lwpr, stck_clpr and acml_vol as strings only
  under SDK policy. The [adjustment contradiction](candle-evidence-2026-11-05.md)
  still blocks normalization.
- Toss OpenAPI 1.2.32 and FAQ above, /api/v1/candles interval 1d,
  literal adjusted true or false. Require result.candles (up to 200),
  KRW, timestamp at explicit local midnight +09:00, openPrice, highPrice,
  lowPrice, closePrice and volume as strings. KRX + NXT with a KRX-only
  source for instruments without NXT trading. No venue selector.
- Meritz export above, ohhts_1002_003r J, literal mod_stpr_cls_code
  0 or 1. Require rsp_cd string 0000 and data array. date YYYYMMDD,
  oprc, hprc, lprc, stck_clpr and acml_vol as unsigned integers only.
  J includes after-market trades even with exch_use_yn Y. TJ with Y is
  not a substitute as volume scope is unresolved. Toss and Meritz rows
  must be newest first. No required symbol echo in either published shape.
