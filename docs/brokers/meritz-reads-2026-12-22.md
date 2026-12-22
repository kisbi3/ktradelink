# Meritz order book and error envelope

Checked 2026-12-22 KST for [#17](https://github.com/kisbi3/ktradelink/issues/17), after the
[ticker evidence](meritz-ticker-2026-12-19.md). Four live token requests have been sent with
the maintainer's approval, and no quote request. The quote rules below are untested against
the Meritz server.

## Sources

| Source | Revision seen |
| --- | --- |
| [REST export](https://openapi.imeritz.com/api-spec/download/json) | `generatedAt` 2026-12-22 17:59:01 (an 18:16:00 export differs only in that field), SHA-256 `e973a21b287178a8d35aa2e45294a72c0575869050b45668edbf7f32ba32b6df` |
| Trading MCP [`corrections.json`](https://github.com/meritz-securities/open-api-mcp/blob/f47c1e68acb4dbc079cffb4085ad2f6952b311e6/meritz/data/corrections.json) and [`client.py`](https://github.com/meritz-securities/open-api-mcp/blob/f47c1e68acb4dbc079cffb4085ad2f6952b311e6/meritz/client.py) | Commit `f47c1e68`, 2026-12-21 |
| [llms-full.txt](https://openapi.imeritz.com/llms-full.txt), the portal's own summary and FAQ | SHA-256 `a1662ad30404df4642a357bd79fbdee0ca6b6cae164f1f85581ec31fca27b234` |

## No paper environment

The portal FAQ "Open API 모의투자 기능 있나요?" (post dated 2026-09-17, read again on
2026-12-22) says Meritz does not offer Open API mock trading. The
[publisher README](https://github.com/meritz-securities/open-api/blob/9195cdcfbec8e27934f39a688c288837a40c9fe9/README.md#L155)
says the account behind an app key is a real one. The paper environment stays closed.

## Order book `ohhts_1001_005r`

- `GET /market/v1/orderbook` with `mrkt_div_code=J` (KRX) and `iscd`, plus the same
  `authorization` and `mac_address` headers as the ticker.
- `data` holds ten ranks as JSON numbers: `askp`, `askp2` … `askp10`, `bidp` … `bidp10` and
  `askp_rsqn1` … `bidp_rsqn10`. The first price has no digit.
- An unregistered code can still answer `0000`. The publisher says to check `shrn_iscd`, so
  a missing or different echo is rejected.
- `prpr_hour` has a time without a date and is not used as a timestamp.
- The export does not say how an empty rank looks. A zero price is rejected, not guessed.

## First live token answers

Every live request below was approved by the maintainer. All times are 2026-12-22, KST. No
answer text, key or token was kept, and no quote has been sent.

| Time | Request | Answer |
|---|---|---|
| 19:21, 19:57 | Token, as the SDK sent it | HTTP 200, refused by the decoder |
| 20:00 | The same headers, shape check only | HTTP 200, `text/html`, 381 bytes, contains "blocked" |
| 20:00 | With `accept: */*` and `user-agent: python-http-client/3` | HTTP 200, `application/json`, a token |

So the server answers a request without these headers with a block page, although the status is
200. The publisher documents no such rule. Its [own client](https://github.com/meritz-securities/open-api-mcp/blob/f47c1e68acb4dbc079cffb4085ad2f6952b311e6/meritz/client.py#L21-L25)
names itself. Which of the two headers is required was not tested, so the SDK sends both, on
token and quote requests. The default value names Python's HTTP client only, no user, host or
project. A caller can set its own name with `meritz_client_name`, which was not tested live.
Any answer that starts with `<` is now `broker_answered_with_web_page`, without its text.

The accepted answer had `access_token`, `token_type` and `scope` as strings, `expires_in` as an
integer and one more field. The former exact-field rule would have refused it too. The common
specification lists only `access_token`, `token_type` and `expires_in`, and the publisher's
client reads only `access_token` and `expires_in`. The decoder needs those two, refuses a
`token_type` other than bearer and ignores harmless extra fields. A refusal names the field in
`detail`, such as `token: expires_in`, never its value.

The common specification treats a readable `rsp_cd` outside its success codes as an error, and
the publisher's [OAuth check](https://github.com/meritz-securities/open-api-codegen-mcp/blob/d5898adf5d08dce46c36e45d89ef88a7fef6fc61/meritz_codegen/python.py#L241-L262)
does the same for `code`. A token next to such a status is refused and not cached.

## Damaged success code

The portal documents `rsp_cd` `0000` for success. The publisher's own MCP lists calls where
practice differs: the ticker and the order book return HTTP 200 and valid `data`, but `rsp_cd`
contains NUL bytes and `rsp_msg` is empty. Requiring `0000` would refuse every quote.

A code containing a NUL is therefore treated as unreadable, and the mandatory `shrn_iscd` echo
and the prices decide. Every other code must still be exactly `0000`. The exact bytes are not
published and have not been seen here.

## Errors

- A bad app key is HTTP 403 with `EGW00103`, says the MCP client. Other errors are documented as
  HTTP 500 with `rsp_cd`, `rsp_msg` and sometimes `rsp_sub_msg`. The previous
  parser accepted only the first two, so an error with `rsp_sub_msg` became a plain server
  failure. An expired token reported that way would have been kept.
- The FAQ defines `EGW00201` as exceeding the calls per second. It now maps to
  `RateLimitExceeded` along with `EGW00200`.
- Published limits differ. The [common specification](https://openapi.imeritz.com/apiservice/common)
  gives 10 REST calls per second for one app key, all calls and PCs combined. The FAQ says 20 in
  total, the MCP catalogue 20 for each quote, and the pinned OpenAPI file 10 for the ticker. The optional local pacing stays at 100 ms per read.
- `detail` shows a code of the forms seen in publisher material: three capitals and five
  digits, or four to five digits. Messages are never kept.

## Candles are not enabled

- Daily `ohhts_1002_003r`: `J` includes trading after the regular session, whatever
  `exch_use_yn` says. A regular close needs `TJ` with `Y`, which mixes KRX and NXT. Neither
  is the KRX regular session that `fetch_ohlcv` promises.
- Minutes `ohhts_kapi_005r`: a bar has `cntg_hour` (HHMMSS) and no date.
