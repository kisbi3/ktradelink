# Market data controls and source checks, 2026-12-19 KST

Public documentation only. No broker API calls, credentials, captured data or
rights assumptions. The [previous rate ledger](rate-limit-error-evidence-2026-11-05.md)
records the evidence classes and conflicting observations. These intervals
are optional **SDK policies** for one client, never guarantees of app-wide
quota, entitlement or gateway acceptance.

| Broker | Data spacing | Token spacing | Basis and limitations |
| --- | ---: | ---: | --- |
| KIS | 50 ms live, 500 ms paper | 60 s | Publisher example pacing and README reissue note, not a quota contract. |
| Kiwoom REST | 334 ms across reads | 1 s | SDK-wide conservative choice from the [ka11081 check](daily-regular-ohlcv-2026-12-12.md), not evidence for other TRs or an overall quota. |
| LS | 100 ms | 1 s | t1102 lists 10 TPS. No inferred app quota. |
| DB | 200 ms for PRICE | 1 s | 5 TPS PRICE in the publisher SDK. Temporary reductions remain possible. |
| Toss | 67 ms for MARKET_DATA | 200 ms | Client × group ceilings 15/s and 5/s. Limits can change. |
| Meritz | blocked | blocked | No enabled public connection. |

One-second token intervals for Kiwoom, LS and DB are local backpressure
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
