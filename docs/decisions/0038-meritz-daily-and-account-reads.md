# ADR 0038 — Meritz daily bars and account reads

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The
maintainer approved the scope before implementation. Extends
[ADR 0022](0022-bounded-regular-daily.md), [ADR 0034](0034-kiwoom-paper-account-reads.md)
and [ADR 0037](0037-meritz-order-book.md).
[Evidence](../brokers/meritz-reads-2026-12-22.md#daily-bars-and-account).

Meritz has no paper environment. These are the first public reads of a **live account**. No
order method is added for Meritz.

## Decision

| Method | Request | Values |
| --- | --- | --- |
| `fetch_ohlcv(session="extended")` | `GET /market/v1/candles/days` with `mrkt_div_code=J`, `mod_stpr_cls_code=0`, `from`, `to` | `date`, `oprc`, `hprc`, `lprc`, `stck_clpr`, `acml_vol` |
| `fetch_balance()` | `GET /accounts/v1/me/deposit` | `tfam`, `d1_aft_tfam`, `d2_aft_tfam`, `oder_able_cash_amt`, `drng_able_amt` |
| `fetch_positions()` | `GET /accounts/v1/me/holdings?nthn_rmnd_incu_yn=N` | `iscd`, `isnm`, `rmnd_qty`, `byng_unpr`, `psnt_prc`, `vltn_amt`, `vltn_prls_amt`, `ert` |

- **A separate session label.** `J` includes trades after the regular session. `Candle.session`
  gains the value `extended`, and the caller must ask for it. The default `regular` is still
  refused for Meritz. [ADR 0052](0052-one-extended-daily-bar.md) later added `exch_use_yn=N` to the
  request and `extended` for Kiwoom.
- **Coverage.** The checks of ADR 0022 apply: every required date up to `limit`, no row on a known
  closure or at or after `until`, one page, no partial result. Rows before `since` are checked and
  skipped. A range over one year is refused
  before anything is sent.
- **As received.** Amounts and quantities are not compared, corrected or summed. A missing optional
  value is `None`. A missing deposit, code or quantity refuses the whole answer.
- **Sellable quantity** is not in the response, so `sellable_quantity` is `None`.
- **Overseas rows are left out**, by the documented `pros_trgt_cls_code` `J` only. Their prices use
  another currency, which `Position` cannot express. Only rows marked `1` (domestic) are returned.
  A missing or unknown mark refuses the whole answer, since the currency would be unclear.
- **Status.** Account reads accept `5766`, `5762`, `5820`, `5822` and `0000`. The NUL tolerance of
  ADR 0037 covers quotes, now including daily bars, but not account answers. `5820` and `5822`
  mean no holdings only when `data` is absent. Data next to such a code is returned.
- **More pages** (`5762` or `tr_cont` `1`) raise `IncompleteAccountData`, and an unknown `tr_cont`
  raises `ResponseSchemaError`. This covers the balance too, although the publisher describes it as
  a single page. No continuation is sent.
- **Gates.** `allow_account=True` is required on top of `allow_network`, `accept_unverified` and the
  device value. The live exception covers these two methods and this broker only. Nothing retries.
- **Privacy.** Reprs hide amounts, names and codes. Errors carry field names and short codes only.
- Decoding is in Python, like the other account reads. The native contract stays 7.

## Not included

Minute bars (no date in the response), the combined `TJ` market, raw prices, continuation, orders,
order lookups and overseas holdings. [ADR 0046](0046-meritz-us-account-reads.md) later added US cash and shares.

## Unverified

All three requests were [answered live](../brokers/meritz-reads-2026-12-22.md#first-live-daily-and-account-reads)
after this decision. Unknown: whether amounts equal the broker's own screen, the format of a real
holding row, when the current day's close becomes the regular close, and which venues the trades
after the regular session come from. The daily response has no symbol, so a wrong instrument could
not be detected.
