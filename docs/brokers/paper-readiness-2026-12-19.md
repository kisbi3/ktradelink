# Paper REST readiness for six brokers · 2026-12-19 KST

Scope is offline KR equity market data for #17. The private
[readiness check](../../src/ktradelink/_paper.py) uses no keys or accounts.
The readiness check adds no route to the public client or transport.
No live gateway has been verified. [Kiwoom paper reads](kiwoom-paper-reads-2026-12-22.md)
on 2026-12-22 are the only gateway evidence and postdate this check. Any future authenticated check
needs separate approval for the broker, environment and operations.

| Broker | Ticker | Order book | Daily | Paper REST decision |
| --- | --- | --- | --- | --- |
| KIS | FHKST01010100 | FHKST01010200 | Blocked | Candidate on `https://openapivts.koreainvestment.com:29443` |
| Kiwoom REST | ka10001 | ka10004 | ka11081 | Candidate on `https://mockapi.kiwoom.com` |
| DB | PRICE | HOGA | CHARTDAY | Input metadata only, no server binding |
| LS | Blocked | Blocked | Blocked | REST routing unverified |
| Toss | Blocked | Blocked | Blocked | No documented paper server found |
| Meritz | Blocked | Blocked | Blocked | Publisher excludes paper |

All six block paper `load_markets`. A `documented_candidate` needs both a
reviewed method and a matching SDK paper capability and authentication
origin. A missing capability or changed origin closes the gate. KRX is the
requested venue only. No result asserts the exchange of a returned quote,
entitlement, available trading hours, latency or redistribution rights.

## Offline reproduction

```python
from ktradelink._paper import paper_profile, plan_db_paper_request

assert paper_profile("kis").state == "documented_candidate"
assert paper_profile("ls").origin is None
assert paper_profile("db", "fetch_ohlcv").state == "metadata_only"
example = plan_db_paper_request(
    "fetch_ohlcv", "005930", environment="paper", venue="KRX",
    since="2026-01-02", until="2026-01-05", adjustment="adjusted",
)
assert example.tr_code == "CHARTDAY"
```

Run `python -m pytest -q tests/test_paper_readiness.py` to check all 24
broker/method combinations, route drift, DB input constraints, production
isolation and transport rejection. The test compares field shapes with
offline live templates. The DB helper never builds a live template.

## DB evidence and remaining gates

Reviewed the official SDK at `564b5100b80a3a785468b77ee8c0557f6edcfdeb` on
2026-12-19 KST. The [environment table](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/README.md#L684-L695)
describes one REST origin `https://openapi.dbsec.co.kr:8443` and server routing
by app key properties. The [support matrix](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/docs/api_support_matrix.md#L53-L59)
marks PRICE and HOGA for demo, as does its
[chart section](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/docs/api_support_matrix.md#L153-L157)
for CHARTDAY. Examples and endpoint definitions at that revision follow.

| Source | Offline mapping |
| --- | --- |
| [PRICE](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/examples/kr_stock_quote/kr_stock_inquire_price.py) and [HOGA](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/examples/kr_stock_quote/kr_stock_inquire_orderbook.py) | [POST quote paths](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/dbsec_sdk/apis/kr_stock_quote/endpoints.py), `In.InputCondMrktDivCode=J`, bare short code in `InputIscd1` |
| [CHARTDAY](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/examples/kr_chart/kr_chart_chart_day.py) | [POST chart path](https://github.com/DBsecurities/dbsec-open-api/blob/564b5100b80a3a785468b77ee8c0557f6edcfdeb/dbsec_sdk/apis/kr_chart/endpoints.py), same selectors plus two explicit dates as `InputDate1` and `InputDate2` in YYYYMMDD, `InputOrgAdjPrc` 0 raw or 1 adjusted |

The [earlier ledger §5.6](paper-environment-evidence-2026-11-05.md)
records conflicting portal wording and a 2025 notice (DP11) about quotes
served by the production quote system. Its present scope, including charts,
is unverified. A quote or successful status alone cannot identify a key's
environment. See also the [daily evidence](daily-regular-ohlcv-2026-12-12.md)
for session and volume limits. No completeness or regular-session claim
attaches to CHARTDAY.

Before considering a DB paper connection, establish how a paper key can be
distinguished safely from a production key, reconcile per-route availability,
and separately review isolation of token issuance and caches. The current
object has no origin or authentication fields. The SDK refuses a DB paper
credential identity. There is no conversion into a sendable request.

## LS evidence and remaining gates

[Service information](https://openapi.ls-sec.co.kr/about-openapi) and
[onboarding](https://openapi.ls-sec.co.kr/howto-use) were checked on
2026-12-19 KST. Neither page provides a pinned revision. Separate key
enrollment does not establish how to route a paper REST token or t1102.
The [earlier ledger §4](paper-environment-evidence-2026-11-05.md) records
`simulationUrl` for WebSocket. The
[public TR guide](https://openapi.ls-sec.co.kr/api/apis/public/tr-guides.json?download=true)
revision `20261202071727420` is pinned in the
[2026-12-19 controls ledger](market-data-controls-2026-12-19.md).
Require publisher evidence for the paper REST token destination, routing
rule and eligible market-data TRs. Neither a WebSocket port nor a sample
onboarding request establishes t1102 paper support. No probe or live fallback.

## Other publisher sources

Checked 2026-12-19 KST. The previous [paper ledger](paper-environment-evidence-2026-11-05.md)
retains historical observations and contradictions.

- KIS [paper origin](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/kis_devlp.yaml#L29),
  [price](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_price/inquire_price.py#L60-L62)
  and [book](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_asking_price_exp_ccn/inquire_asking_price_exp_ccn.py#L59-L61)
  include demo settings. Token expiry timezone remains caller-specified.
- Kiwoom [service](https://openapi.kiwoom.com/intro/serviceInfo) and
  [mock information](https://openapi.kiwoom.com/intro/mockInvestInfo) describe
  separate enrollment. No immutable page revision was shown. See the
  [per-TR records](market-data-controls-2026-12-19.md) and
  [regular daily evidence](daily-regular-ohlcv-2026-12-12.md) for the
  adjusted ka11081 path. One paper key was later accepted for the three
  [listed reads](kiwoom-paper-reads-2026-12-22.md). Other keys remain untested.
- Toss [OpenAPI 1.2.32](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json)
  lists one server. The absence of a documented paper route leaves the
  check blocked. Meritz explicitly excludes mock trading in its
  [publisher README](https://github.com/meritz-securities/open-api/blob/9195cdcfbec8e27934f39a688c288837a40c9fe9/README.md#L155).

## PR #57 — Read-only operator checks and enrollment

Rechecked 2026-12-19 KST. No login or broker request was made. The
[operator procedure](../usage/paper-smoke.md) handles one instrument
and one method at a time. The engine also keeps the existing Kiwoom
regular daily candidate under the separate daily evidence above.

- KIS [FAQ](https://securities.koreainvestment.com/main/customer/support/_static/TF04fg000000.jsp?mctgr=04)
  describes the app and website entry points. The
  [publisher SDK](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/README.md)
  describes account and ID linkage, API enrollment and distinct paper keys.
  Rechecked the demo origin and both TRs at the same revision linked above.
  KIS expiry timezone remains unresolved.
- Kiwoom's service and mock pages above describe separate application,
  IP registration, the paper tab, SMS and a one-time download. At
  `9234fda16a6631588e210a608cabf66186dc40ef` the
  [auth source](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/core/auth.py)
  maps demo to the mock token origin. Rechecked
  [ka10001](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/examples/국내주식/종목정보/get_domestic_stock_info.py)
  and [ka10004](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/examples/국내주식/시세/get_domestic_stock_quote.py)
  paths. Do not reinterpret unsupported signs as absolute prices.

Enrollment pages do not publish immutable revisions. The operator book
limit is a local cap on decoded output. The broker can return more depth.
A successful offline check says nothing about credentials or production
availability. No account or order operations are in scope.
