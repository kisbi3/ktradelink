# ADR 0019: Offline daily (`1d`) candle request plans and contract

- Date: 2026-12-07 (Asia/Seoul)
- Status: **proposed for independent review; offline implementation only**.
  Not a public `fetch_ohlcv` API, no Rust candle decoder yet, no transport
  wiring, and nothing is live- or paper-verified. Merging this authorises
  no broker call, credential use, account access or order.
- Related: Issue #17; builds on ADR 0003 (`Candle` value contract),
  ADR 0007 (`_request_plan` conventions), ADR 0014 (`_order_book_plan`
  pattern) and ADR 0016 (KR symbol grammar).
- Evidence: [`docs/brokers/candle-evidence-2026-11-05.md`](../brokers/candle-evidence-2026-11-05.md)
  (§2–§7, §10 G-V1–G-H3).

## Context

`ktradelink.models.Candle` (ADR 0003) fixes the normalized daily equity bar
contract: `timeframe="1d"`, `session="regular"`, explicit `adjustment`
(`"raw"` or `"adjusted"`), `Decimal` OHLC prices and canonical `YYYY-MM-DD`
`session_date` anchored to Asia/Seoul midnight. The 2026-11-05 six-broker
candle audit documented every broker's daily route along with sharp
divergences in venue selectors, adjustment flags, date-range inputs, page
limits and after-market inclusion.

## Decision

1. **First scope: `1d` / `KRX` / `regular` / single page.**
   `src/ktradelink/_candle_plan.py` adds `DailyCandleRequestPlan` and
   `plan_daily_candle_request(...)` as a private, strictly offline template
   builder mirroring `_order_book_plan.py`:
   - `timeframe` must be `"1d"` (`1m` blocked by G-V4 session coverage;
     `1w`/`1M`/`1y` blocked by G-W1 undocumented label anchor).
   - `venue` must be `"KRX"` (G-V1) and `session` must be `"regular"`.
   - `adjustment` must be explicitly `"raw"` or `"adjusted"` (no default).
   - **Single request only:** no automatic continuation or retry loop
     (G-R2); continuation headers are fixed to initial-page values.
   - **No silent parameter drops:** if a broker's route lacks a `since` or
     `limit` input, passing one raises `QuotePlanUnavailable`.
2. **Per-broker planned routes (3 of 6 brokers):**
   - **Kiwoom REST (`ka10081`, `POST /api/dostk/chart`, `live` and `paper`):**
     KRX bare 6-digit `stk_cd`; `adjustment="adjusted"` only
     (`upd_stkpc_tp="1"`, `base_dt`-relative; `"raw"` rejected because `0`
     is undocumented); requires `until` (`base_dt`), rejects `since` and
     `limit`.
   - **LS (`t8451`, `POST /stock/chart`, `live` only):**
     uses `t8451` (not `t8410`, which lacks a venue selector, G-V1) with
     `exchgubun="K"`, `gubun="2"`, `comp_yn="N"`, `cts_date=""`,
     `sujung="Y"` (`adjusted`) or `"N"` (`raw`), `sdate`/`edate` from
     required `since`/`until`, and `qrycnt` as String `"1"`–`"500"`
     (OpenAPI uncompressed cap, default `500`).
   - **DB (`CHARTDAY`, `POST /api/v1/quote/kr-chart/day`, `live` only):**
     `InputCondMrktDivCode="J"`, bare 6-char `[0-9A-Z]` `InputIscd1`
     (ADR 0016), `InputDate1`/`InputDate2` from required `since`/`until`,
     `InputOrgAdjPrc="1"` (`adjusted`) or `"0"` (`raw`), headers
     `cont_yn="N"` and `cont_key=""`; rejects `limit` (no `dataCnt` on
     `CHARTDAY`).
3. **Explicitly refused brokers (fail closed):**
   - **KIS (`FHKST03010100`):** refused while `FID_ORG_ADJ_PRC` `0` vs `1`
     contradicts across publisher examples (§2.8).
   - **Toss (`/api/v1/candles`):** refused for `venue="KRX"` because Toss
     has no venue selector and its FAQ describes REST candles as KRX+NXT
     integrated (G-V1).
   - **Meritz (`/market/v1/candles/days`):** refused for `KRX`/`regular`
     because `J` includes the after-market (G-V3), `rsp_cd` has documented
     NUL-byte corruption (G-S2) and no paper environment exists.
4. **Deferred to follow-up PRs:**
   - Rust core `CoreCandle` + broker candle decoders (`CONTRACT_VERSION=3`)
     normalizing output to ascending `session_date` with duplicate-date
     rejection and no `""`→`0` coercion (G-E1).
   - Transport wiring and public `BrokerClient.fetch_ohlcv(...)`.

## Not verified (stated limits)

- **Nothing here is live- or paper-verified.**
- Whether LS `t8451` `qrycnt` accepts string vs number at the gateway,
  whether DB `CHARTDAY` returns `CntgVol` vs `AcmlVol`, and whether KRX
  regular-only session scope holds on LS/DB/Kiwoom daily routes all remain
  unverified until authorized fixtures exist.
