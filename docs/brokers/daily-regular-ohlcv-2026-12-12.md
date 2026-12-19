# KRX regular daily history evidence · 2026-12-12 KST

Scope for [ADR 0022](../decisions/0022-bounded-regular-daily.md).
Only public documentation and publisher source were inspected. The checksums
below identify the downloaded documents on this date. Dynamic pages can change
without a publisher release number. No brokerage session or account was used.

## Kiwoom REST

- [Mobile ka11081](https://openapi.kiwoom.com/m/guide/apiguide/07/ka11081)
  and [desktop detail](https://openapi.kiwoom.com/guide/apiGuideContents/07/ka11081)
  via the [API guide](https://openapi.kiwoom.com/guide/apiguide).
  Neither view exposed an immutable revision.
- Mobile HTML SHA-256 `3261f3e79da41521117e2d5f151c6feb0f9dd18057117f08e8cbbbc0fdfc0b12`.
  Desktop HTML SHA-256 `59ded3c1c8d34d2d5a73b02a42ce13807a00aaba8bfffc86610c0bee0595ce5a`.
- [General daily ka10081](https://openapi.kiwoom.com/m/guide/apiguide/07/ka10081)
  uses `stk_dt_pole_chart_qry`. Its current flag descriptions do not establish
  the session or flag semantics of another route. ADRs 0019/0020 and their
  [original evidence](candle-evidence-2026-11-05.md) retain offline scope.

| ka11081 publisher observation | SDK interpretation or restriction |
| --- | --- |
| 주식일봉차트정규장조회요청, POST `/api/dostk/chart`, live `https://api.kiwoom.com`, paper `https://mockapi.kiwoom.com` | Only this regular-session route. Paper availability for a particular key or symbol remains untested. |
| Bearer authorization, `application/json;charset=UTF-8`, `api-id` on request and response, continuation headers | Send `ka11081`, first request `cont-yn=N`, empty `next-key` as in the example. Require the matching response API ID. Do not store or follow a cursor. |
| `stk_cd` uses bare KRX examples and suffixed NXT/SOR forms. Response table marks `stk_cd` optional. | Send six ASCII digits. Require an exact root symbol echo, including leading zeros. Missing echoes fail. No independent exchange attestation. |
| `base_dt` uses YYYYMMDD. The example explains `upd_stkpc_tp="1"` relative to a rights event and its base date. | Adjusted as of the last requested Seoul date. A later corporate action may be absent. No raw flag assumption. Neither start nor limit is sent. |
| Example has integer `return_code=0` and a `result_list` array, with newer dates first. | Require that typed status and array. Reject ambiguous shapes. Sort once and reject duplicates. Page order, inclusion of the base date, retention and completeness are unverified. |
| Row strings `dt`, `open_pric`, `high_pric`, `low_pric`, `cur_prc`, `trde_qty`. Prices in KRW, volume in shares. Example includes zero quantity. | Require all six fields even though the table uses optional markers. Use `cur_prc` (현재가) for the bar's current closing value. Final close and completion are unverified. Preserve positive decimal prices and zero volume. Reject zero or signed prices until their meaning is established. |
| Both guide views displayed 3 requests/second for this TR on the check date. | One quote request per call, no automatic retry or continuation. There is no cross-call rate scheduler or guarantee of quota, entitlement or redistribution rights. |

## Calendar and continuation limits

The [KRX closure evidence](krx-regular-closures-2026-12-12.md) describes
the 2020–2026 date filter. The publisher guide does not establish behavior
for a closed `base_dt`. The SDK preserves the date and verifies returned
labels. It does not retry a rejected request against an earlier date.

The ka11081 header tables describe optional `cont-yn` and `next-key` and a
50-character key field. With a `Y` response the next example request
carries the response flag and key. The SDK checks for a nonempty visible
ASCII key of at most 50 characters and excludes commas to avoid ambiguous
combined headers. It accepts absent, empty or `N` flags only with an absent
or empty key. These restrictions and the private eight-page replay ceiling
are SDK policy. Real key alphabet, terminal headers, overlap, page direction
and page size remain unverified. No cursor is followed by the public client.

The existing [error-code ledger](rate-limit-error-evidence-2026-11-05.md)
and ADR 0017 govern mapped Kiwoom body errors. The observed API ID, current
price field and base-date semantics still require independent review and
authorized gateway evidence. No market data or publisher response was copied
into fixtures.

## Other routes checked on the same date

| Broker and source | Decision |
| --- | --- |
| KIS [daily item chart](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_itemchartprice/inquire_daily_itemchartprice.py) blob `77f0eac28baba0c55a87ad05cc2aba67c12b73f6` and [daily price](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_price/inquire_daily_price.py) blob `2e68aa79ecba8407405843e51071346615c53414` | The samples describe opposite adjustment flags. Item chart uses 0 for adjusted and 1 for original. Neither sample establishes regular-only OHLCV for this contract. Blocked. |
| LS [t8451](https://openapi.ls-sec.co.kr/guide/api/afda5e31-3414-4463-8f89-035b59cc170d?type=rest&api=12320341-ad85-429a-90bd-5b3771c5e89f) SHA-256 `445482b6bdc1369d73d4872779245de76f165c499ff698984dbc7519bcb9587e` | No regular-only coverage established. Retain private offline planning and decoding. |
| DB [CHARTDAY](https://openapi.dbsec.co.kr/api/apis/guide/tr/property/5d393437-fb83-4602-9f1c-570d0ec0b6ce) SHA-256 `16251b6327e67f6ade858b63152b9276e3a542e2dd6b1138fe61218c48075b4a` | Regular-only scope and the conflicting volume fields remain unresolved. Keep the offline route separate. |
| Toss [OpenAPI 1.2.32](https://openapi.tossinvest.com/openapi-docs/latest/openapi.json) SHA-256 `c5575957e7e6c898da2fb3c825f4f37498a56d5cc02636868844bfa7b58609a1`, [FAQ](https://openapi.tossinvest.com/openapi-docs/faq.md) SHA-256 `7d89e347d0af66deed456b53c3fc0de50b594327a7ccfdc83ac37770e032c969` | Integrated KRX and NXT candles without a verified KRX selector. Blocked. |
| Meritz [API spec](https://openapi.imeritz.com/api-spec/download/json), generated `2026-12-12 13:05:47` as published, SHA-256 `e69ca870cf328f5821e5e5309f365c1a986763ecceec84b6c9bf3180561da82a` | `ohhts_1002_003r` J includes after-market data. A regular close on a mixed series does not establish regular-only OHLCV. Blocked. |
