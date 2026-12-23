# ADR 0048 — Meritz limit orders on a live account

Proposed 2026-12-23 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked to try orders at
Meritz. Extends [ADR 0041](0041-kiwoom-live-account-and-orders.md) and
[ADR 0047](0047-meritz-order-lookups-and-us-minutes.md). Meritz has no paper environment, so **every order trades with
real money**. [ADR 0001](0001-scope-and-architecture.md) requires a dedicated safety review before order routing. The
independent review of this change has to be that review.

## Evidence

[Meritz Open API portal](https://openapi.imeritz.com/) specification export, `generatedAt` 2026-12-22 17:59:01,
SHA-256 `e973a21b287178a8d35aa2e45294a72c0575869050b45668edbf7f32ba32b6df`, with the corrections file of the
publisher's `open-api-mcp`.

| Action | KRX | US |
| --- | --- | --- |
| Buy, sell | `POST /trading/v1/orders/buy`, `/sell` | `POST /trading/v1/overseas/orders/buy`, `/sell` |
| Amend, cancel | `POST /trading/v1/orders/modify`, `/cancel` | `POST /trading/v1/overseas/orders/modify`, `/cancel` |

- Success is `rsp_cd` `0001` with `data.oder_no` and `warn_cls_code` `0`.
- Another `warn_cls_code` means that the order was **not accepted**, although `rsp_cd` still says success. The publisher
  lists 1 to 9 and a to h for KRX, and 1 to 3 for US orders. Some are accepted if sent again with `warn_cnfr_yn` Y.
- Every error is HTTP 500, whatever its kind.
- A change names the number of the order to change, which is that of the last amendment.
- A US change also needs the order date and a share count, and takes no symbol.

## Decision

- `create_order`, `amend_order` and `cancel_order` need `allow_account=True`, `allow_orders=True` **and
  `allow_live_orders=True`**, as for Kiwoom live. At most one order is written per call and nothing is sent again.
- **Limit orders only**, for whole shares, on `KRX` (`exch_kind_code` 01) and US exchanges. Market, stop, credit and
  reserved orders, NXT and SOR stay closed. US prices have at most four decimals.
- **A warning is never confirmed.** `warn_cnfr_yn` is always `N`. A held order raises `BrokerRejected` with
  `order_held_by_warning` and the code. Only the codes published for that market count, so 4 to 9 and a to h are unclear
  for a US order. A warning together with an order number is unclear too.
- **Everything else is `OrderOutcomeUnknown`**, including every HTTP error. The publisher sends timeouts and refusals
  alike as HTTP 500, so the status cannot prove that nothing was accepted. `detail` keeps the short broker code.
- **KRX changes.** A given share count is sent as a partial change, so nothing beyond it is touched. `cancel_order`
  without a count cancels the whole order.
  - A KRX cancel leaves out `oder_cls_code`. The publisher allows that, and otherwise wants the type of the original,
    which can be a market or conditional order placed in another app. A US cancel requires it, hence the check below.
  - `oder_cond_cls_code` stays `0`. The other published conditions, IOC and FOK, leave nothing open to cancel.
  - A KRX amend requires `oder_cls_code`, described as the type of the order and not of the original. `01` with the new
    price is sent, so it asks for an ordinary limit order whatever the original was.
- **US changes** first read today's open US orders, because the change itself names neither symbol nor exchange. The
  order's date and remaining shares are sent. The answer has to be a completed lookup (`5766`), every row in it needs an
  order number, and the number must be listed exactly once over all countries. That row, as received, has to **show an
  ordinary open limit order**; see the table below. Anything else writes nothing. The error is `order_not_in_open_list`,
  or a schema or lookup error if the answer itself is unusable, always with `NOT_SENT`.
- **`venue="US"`** accepts an exchange only if the answer repeats the symbol with a positive price. A name without a
  usable price stops the call before the order.
- `OpenOrder.date` and `OpenOrder.venue` are new and set only for US orders at Meritz.
- The transport rebuilds each request and compares it before writing.

## What a US change needs from the listed order

A missing value is a mismatch, except where the ordinary value is itself blank. A zero has to be sent as a zero: a
missing, null or empty number does not count as one.

| Fields | Needed |
| --- | --- |
| `oder_no` | The caller's order number, once in the whole list. Every other row needs a number too |
| `ovrs_stck_symb_iscd` | The caller's symbol |
| `iscd` | That symbol with a suffix of one or two letters. For `BRK.B` both `BRK.B.` and `BRKb.` are taken, because the publisher shows no example |
| `ovrs_exch_vndr_idno` | NASDAQ, NYSE or AMEX, and the caller's exchange unless the caller said `"US"`. The suffix must not contradict it: `OQ` and NASDAQ need each other, and `NY` and `AX` are bound to theirs. Published examples are all NASDAQ, so another suffix is taken for NYSE and AMEX |
| `ovrs_stck_mrkt_tr_cls_code` | `01`, US |
| `seln_byov_clcd`, `deal_cls_code` | Sell or buy, and both the same |
| `aspr_type_code`, `ovrs_stck_oder_prc` | `2` limit, with a positive price. A cancel has to repeat the type of the original, and only limit orders are in scope |
| `oder_rctf_cncl_cls_code`, `orgl_oder_no` | `0` new with the original given as zero, or `1` amended with another order's number |
| `rctf_cncl_cls_code` | `1` or `2`, not `3` cancelled |
| `ovrs_stck_oder_stat_cls_code` | `0` normal, or `4` not yet accepted without any fill |
| `ovrs_stck_rfus_idnt_code`, `ovrs_stck_rfus_reas` | Blank. The text is never shown |
| `loan_dtl_type_code`, `loan_date`, `loan_srno` | `0000`, blank, and an explicit zero |
| `odqt`, `cntg_qty`, `cncl_cnfr_qty`, `ncnt_qty` | Filled, cancelled and remaining shares together not above the ordered count, with some remaining |
| `cntg_crnc_prc`, `cntg_camt` | Explicit zeros without a fill, and both positive with one. How several fills are priced is not judged |
| `oder_able_qty` | **Equal** to the remaining count. The count is never reduced silently |
| `oder_date` | A date in the calendar |

Not compared, because they do not contradict an open order or have no published values for it: names, times, fees,
units, decimals, `onln_yn`, `oder_cond_cls_code`, and the requested or confirmed amendment counts and requested cancel
count (`rctf_odqt`, `rctf_cnfr_qty`, `cncl_odqt`), whose meaning on an amended row is not explained.

Assumptions of this library that the publisher does not state, to confirm with real rows: an order with status `4` can be
changed, the suffix of NYSE, and how a class share is spelled in `iscd`. The suffix `AX` of AMEX was confirmed on a real row.

## Limits

- **Only two real orders have been sent**, US limit orders for one share each, both cancelled at once. See the
  [run of 2026-12-24](../brokers/meritz-orders-2026-12-24.md). KRX orders, amendments, fills and refusals have been tested with
  synthetic answers only. Every further real order needs its own approval that names the instrument, side, share count and price.
- Only the optional caps of [ADR 0049](0049-order-limits.md) limit one order. Loss and the number of orders are not
  limited, and the price is not compared with the market.
- A price far from the market can still fill, or be refused outside the daily price limit.
- If the live server sends an open limit order in a form that these checks do not expect, it cannot be amended or
  cancelled here. The error says that nothing was sent, and the broker's own app remains.
- The list can change between the read and the change.
- KRX changes do not read the open list. `exch_kind_code` is required and always KRX, and the published KRX order list
  does not say where an order was routed. How the broker handles a change of an order placed on NXT or SOR in another
  app is not known.
- Not known: whether a partial change by the full remaining count behaves like a whole one, how long the open US list
  keeps an order, and whether the table (text) or the example (number) is right for US prices. Text is sent.
