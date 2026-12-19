# Ticker response identity across six brokers

Checked on 2026-12-19 KST for #17. This updates the KIS and Meritz rules in
the [first ticker ledger](six-broker-ticker-decoders.md) and addresses the
[Meritz empty-result finding](rate-limit-error-evidence-2026-11-05.md).
The evidence covers publisher documentation and offline decoding of
synthetic responses. No paper or live account was used.

## What binds a response to a symbol

| Broker | Private Rust ticker decoder | Remaining limitation |
| --- | --- | --- |
| KIS | Check `output.stck_shrn_iscd` when present. | Older synthetic inputs can omit the code. |
| Kiwoom REST | Check root `stk_cd` when present. | Older synthetic inputs can omit the code. Signed prices remain rejected. |
| LS | Require `t1102OutBlock.shcode` and root `rsp_cd` equal to `"00000"`. | A code match does not identify the trading venue. |
| DB | Require root `rsp_cd` equal to `"00000"` and use the requested symbol. | Single-symbol `PRICE` has no documented response code identifying the instrument. |
| Toss | Select exactly one matching `result[].symbol` and require `currency` equal to `KRW`. | Currency does not identify the venue. |
| Meritz | Require `data.shrn_iscd` and root `rsp_cd` equal to `"0000"`. | The ticker remains offline only. |

An echoed symbol must be a string equal to the requested symbol, including
leading zeroes. An empty, padded, differently prefixed or mismatched string
fails. A present null or a number also fails. No code is taken from an
unrelated object. These checks do not establish exchange, account
environment or event time. Public client checks are a separate boundary.

## Publisher evidence

### KIS

The [official FHKST01010100 checker](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_price/chk_inquire_price.py)
identifies `stck_shrn_iscd` as the stock short code. The checked file's Git
blob was `ad79be53fe43e667db13748799458ca66e3ab9d7`. The decoder compares
the field in the same `output` object as `stck_prpr`.

### Meritz

The [official API specification](https://openapi.imeritz.com/api-spec/download/json)
for `GET /market/v1/prices`, TR `ohhts_1001_001r`, marks both `rsp_cd` and
`shrn_iscd` as required strings. The `iscd` notes warn that an unknown
instrument can produce `"0000"` with blank fields or zero values. The decoder
checks the status and short code before reading the price. A matching
instrument can retain a price of zero. That value alone does not establish
a trade. The short code example has six characters and the table lists a
length of nine. The decoder neither pads nor truncates it.

The table marks `stck_prpr`, `oprc`, `hprc`, `lprc` and `acml_vol` as
required numbers and the example uses integers. The offline decoder accepts
unsigned JSON integers without a floating-point conversion. It also keeps
exact price strings and optional OHLC and volume for older synthetic inputs.
It rejects signed and floating-point prices. No transport or automatic MAC
collection is enabled.

The downloaded specification reported `generatedAt` of `2026-12-19 13:33:06`
and SHA-256 `01adcfd6d3c5551c06d649055dd3d69bc988ef14f0a4b8a24db4ac78cfe68bfa`.
A later export can have a different generated timestamp and digest.

### DB

The official [PRICE example](https://openapi.dbsec.co.kr/api/apis/guide/tr/d7f6a691-8fe6-4733-901f-c2535417dc46)
and [field table](https://openapi.dbsec.co.kr/api/apis/guide/tr/property/3be5fa4b-e576-4e5d-903b-7ff70d39d42b)
place `InputIscd1` in the request's `In` object. Neither documents a symbol
in `Out`. A different TR cannot supply a response identity for this one.
The status and volume policies in [ADR 0015](../decisions/0015-db-toss-candidate-wire.md)
and [ADR 0018](../decisions/0018-public-fetch-ticker-db-toss.md) remain in
effect. The published `AcmlVol` is still unmapped.

The two DB downloads supplied no release version. Their SHA-256 digests
were `6017533ab47fefefd3a585321b83a6b8a42d1cd4402568bdd635ca7d01743867`
for the example and
`a16222751d181c8471a0158485acd20b8214f12bfcf28322b105938fd8453fad`
for the field table. The unchanged Kiwoom, LS and Toss rules use the
publisher references in the [first ticker ledger](six-broker-ticker-decoders.md).
