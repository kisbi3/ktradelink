# ADR 0034 — Kiwoom paper account reads

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17).
The maintainer approved this design before implementation. It adds the first
public account reads. It adds no order and enables no live account.

## Evidence

Publisher sources, read 2026-12-22:

- [Kiwoom-REST-API specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json)
  and the [kt00001](https://openapi.kiwoom.com/m/guide/apiguide/08/kt00001) and
  [kt00018](https://openapi.kiwoom.com/m/guide/apiguide/08/kt00018) guides. Both use
  `POST /api/dostk/acnt` and list the paper origin. No request field takes an
  account number. Amounts are signed, zero-padded strings.
- [Kiwoom plugin](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/kw_surface.py).
  It reads holdings from kt00018 with combined rows and deposits from kt00001
  with the estimated option. This SDK sends the same options.

`kt00005` returns both in one response but has no sellable quantity, so it is not used.
The specification marks every response field optional.

## Decision

| Method | API | Request | Values |
| --- | --- | --- | --- |
| `fetch_balance()` | kt00001 | `qry_tp=3` (estimated) | `entr`, `d1_entra`, `d2_entra`, `ord_alow_amt`, `pymn_alow_amt` |
| `fetch_positions()` | kt00018 | `qry_tp=1`, `dmst_stex_tp=KRX` | `stk_cd`, `stk_nm`, `rmnd_qty`, `trde_able_qty`, `pur_pric`, `cur_prc`, `evlt_amt`, `evltv_prft`, `prft_rt` |

- **As received.** Values are not compared, corrected, estimated or summed. A missing,
  null or empty optional value is `None`, not zero. Rows keep their order and
  repeated symbols, which the publisher's own example contains.
- **Required values.** A balance without `entr`, or a row without `stk_cd` or
  `rmnd_qty`, fails with a static field name. So does text that is not a number.
- **Prices.** A sign in front of `cur_prc` or `pur_pric` is dropped, as in
  [ADR 0031](0031-kiwoom-quote-prices.md). Amounts, quantities, profit and rate keep theirs.
- **Symbols.** `broker_symbol` is the code as received. `symbol` drops the one-letter
  prefix from a six-character code. An unknown format gives `symbol=None`
  instead of failing the page.
- **One page.** A valid `cont-yn=Y` on kt00018 raises `IncompleteAccountData`. Unreadable
  continuation headers raise `ResponseSchemaError`. Part of the holdings is never
  returned. kt00001 returns one record, so its continuation headers are not used.
- **Opt-in.** `allow_account=True` is needed in addition to the two network options. It is
  refused for every configuration except Kiwoom paper. The transport rebuilds the
  exact request and refuses any other account path or API ID.
- **No retry.** A call sends at most one token request and one account request, within
  the existing Kiwoom request interval. Errors use stage `quote`, the existing name for
  any data request.
- **Privacy.** The default `repr` of `Balance` and `Position` shows no field. Errors never
  contain a value. No account number is sent, read or returned.

Decoding is in Python because the values are plain strings with no price model to
share with the Rust decoders. The native contract stays at 7 and these two
methods work without the extension.

The offline projections from [ADR 0029](0029-offline-account-and-order-interfaces.md) are unchanged.
They serve KIS and Kiwoom fixtures, reject other symbol formats and have no
transport.

[ADR 0041](0041-kiwoom-live-account-and-orders.md) later enabled the same reads for live accounts.
[ADR 0035](0035-kiwoom-paper-orders.md) added order lookups, numeric refusal codes in `detail`
and paper orders.

## Not established

- Neither API has been called on the paper gateway. Whether paper accounts support them is
  unknown. Code 8104 maps to `UnsupportedCapability`.
- An invalid double sign such as `--123`, seen in other Kiwoom APIs, is rejected.
- Whether `ord_alow_amt` applies to every instrument, and how margin changes it, is unknown.
- Live accounts, continuation, credit positions, order history and orders are out of scope.
