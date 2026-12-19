# KIS and Kiwoom pre-connection decisions · 2026-12-19 KST

For #58, reviewed publisher material and exercised synthetic inputs only.
No credentials, token requests, broker data or accounts. These are
documentation-based candidates. Acceptance by either gateway is unverified.

## KIS ticker

Reviewed KIS open-trading-api at `f098dc73cd418042d74f3c09c8dc6b80ee50f6a0`.

- [Ticker example, lines 59–71](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_price/inquire_price.py#L59-L71),
  blob `bb6ab22df57b1a5d14fab861f6c1d29272872a84`. Both demo and real use
  FHKST01010100. The query sends `FID_COND_MRKT_DIV_CODE=J` for KRX and
  `FID_INPUT_ISCD` with the unchanged short code.
- [Request helper, lines 442–476](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/kis_auth.py#L442-L476),
  blob `0e722d6f3253033efe3cf2b99845397b2b329655`. It forwards query keys
  unchanged and sets `custtype=P` for regular customers and `tr_cont` to
  the empty continuation argument on this read. Partner routing is excluded.

The SDK and the independent operator check now agree with this example.
This supersedes the lowercase ticker keys and missing public headers
recorded in [the November ledger](live-auth-transport-gates-2026-11-05.md).
It does not show that lowercase keys actually fail or that the returned
quote came from KRX. The separate order-book request already uses the
uppercase selectors and its own TR. No automatic alternate request.

## KIS token lifetime

The [KIS token checker](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/auth/auth_token/chk_auth_token.py#L26-L49),
blob `52cda980ee866f250d06a5ab5227200b223dc1a8`, names the seconds and
absolute expiry fields. The [OAuth portal table](https://apiportal.koreainvestment.com/apiservice-apiservice%3F/tryitout/H0STCNT0)
describes `expires_in` as Number in seconds. It documents a 24-hour
validity period and possible return of the previous token within six
hours. No immutable portal revision was visible. See also the
[SDK reuse note](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/kis_auth.py#L220).

Neither field establishes the time zone of `access_token_token_expired`.
Require that date and the caller's confirmed fixed offset as before.
When `expires_in` is also present, cap reuse by the earlier of the
absolute expiry and the attested start of the token request write plus
the stated seconds. A replayed token can already be partway through its
life. The SDK conservatively accepts only positive JSON integers up to
86,400 for this cap. Malformed values fail before caching. The older
absolute-only example remains accepted. No lifetime or zone is inferred.
The relationship between the two fields on a reused token is unverified.

### Follow-up for #17 and #58

The [KIS helper](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/kis_auth.py#L113-L120)
compares the stored timestamp with the host's local clock. The separate
[KIS AI extensions helper](https://github.com/koreainvestment/kis-ai-extensions/blob/104b87a8f0c2cd4c9e8073efa3de6ae46ff776a6/shared/scripts/do_auth.py#L89-L111)
also parses a timestamp without an offset and compares against local time.
Its [input](https://github.com/koreainvestment/kis-ai-extensions/blob/104b87a8f0c2cd4c9e8073efa3de6ae46ff776a6/shared/scripts/do_auth.py#L225-L239)
comes from the absolute expiry field. The latter file's blob is
`1ce0998be6b7d19505386b42e8236ba7a77454a4`. Neither example specifies
the gateway's timezone independently of the host. Keep the explicit offset
requirement for both environments.

## Kiwoom price signs

Reviewed Kiwoom REST API commit `9234fda16a6631588e210a608cabf66186dc40ef`.

- The [publisher Postman collection](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/postman/kiwoom-openapi.postman_collection.json),
  blob `88138bd9be24a6c39b2c8151fa6e465ce12319ce`, includes ka10001 and
  ka10004. Their field tables describe signed KRW prices. No rule in
  those entries establishes whether a sign represents movement, a signed
  value or another marker.
- [Ticker example](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/examples/국내주식/종목정보/get_domestic_stock_info.py)
  and [book example](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/examples/국내주식/시세/get_domestic_stock_quote.py)
  name price columns without resolving the ambiguity. Request inputs
  follow the examples' JSON body and [client](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/core/client.py#L26-L58).
  The Postman URL examples also show query arguments. That discrepancy
  is unverified and does not justify a second attempt.

After success status and a matching API ID, the public read reports
`quote_signed_price` or `quote_signed_zero` for explicitly signed decimal
strings in the four mapped ticker prices and all twenty book prices.
The check reuses the parsed status envelope. It runs before truncating
book output, ignores change columns and never copies a value into the
diagnostic. Missing or mismatched API IDs take precedence over signed
price classification. Such responses remain rejected. KRX, sign semantics
and timestamp provenance have not been independently verified.

### Follow-up for #17 and #58

The [ka10001 specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json#L1728-L1755)
describes signed price strings. Its [example](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json#L1820)
includes `open_pric` equal to `-0`. The same file documents the
[ka10004 depth fields](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json#L2687-L3244)
(blob `15ee3a916d266a0e4c0a4f77e286e4ec9017ca84`).

The publisher's [Kiwoom Plugin price helper](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/normalize.py#L50-L53)
explains that some signs encode direction relative to the previous day.
Its [ka10004 display code](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/normalize.py#L352-L370)
takes the magnitude on both sides of the book. Its
[quote path](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/normalize.py#L5-L8) uses **ka10007**.
The plugin file's blob is `e6cb4fead9f9a4d47dd68752f90ba1ea174c0f61`.
This establishes a display convention for that example. It leaves the
field-by-field rule for ka10001 and the meaning of signed zero unresolved.
Keep the existing sign errors, including for levels beyond the requested
depth. Do not infer a price, empty level or halt from a signed zero.
