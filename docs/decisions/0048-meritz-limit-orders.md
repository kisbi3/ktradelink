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
- **US changes** first read today's open US orders, because the change itself names neither symbol nor exchange. The
  order's date and remaining shares are sent. The row as received has to **show an ordinary open limit order**; anything
  else writes nothing and raises `order_not_in_open_list`. A missing required value counts as a mismatch.
  - The order number is listed exactly once, over all countries, and the row is a US one.
  - `ovrs_stck_symb_iscd` is the caller's symbol, and `iscd` is that symbol with an exchange suffix. For `BRK.B` both
    `BRK.B.` and `BRKb.` are taken, because the publisher shows no example.
  - `ovrs_exch_vndr_idno` is NASDAQ, NYSE or AMEX, and the caller's exchange unless the caller said `"US"`. The suffix
    must not contradict it. All published examples are NASDAQ with `OQ`, so `OQ` and NASDAQ need each other. `NY` and
    `AX`, from the exchange list, are bound too. Another suffix of one or two letters is taken for NYSE and AMEX.
  - `aspr_type_code` is `2`, limit. A cancel has to repeat the type of the original, and only limit orders are in scope.
  - `oder_rctf_cncl_cls_code` is a new or amended order, `ovrs_stck_oder_stat_cls_code` is `0` normal or `4` not yet
    accepted, `rctf_cncl_cls_code` is not `3` cancelled, and it is not a loan order.
  - Filled and remaining shares together are not above the ordered count, and `oder_able_qty`, the count that can be
    changed, **equals** the remaining count. The count is never reduced silently.
  - The date exists in the calendar.
- **`venue="US"`** accepts an exchange only if the answer repeats the symbol with a positive price. A name without a
  usable price stops the call before the order.
- `OpenOrder.date` and `OpenOrder.venue` are new and set only for US orders at Meritz.
- The transport rebuilds each request and compares it before writing.

## Limits

- **No order has been sent to Meritz.** All tests use synthetic answers. The first one needs its own approval that names the
  instrument, side, share count and price.
- Only the optional caps of [ADR 0049](0049-order-limits.md) limit one order. Loss and the number of orders are not
  limited, and the price is not compared with the market.
- A price far from the market can still fill, or be refused outside the daily price limit.
- If the live server sends an open limit order in a form that these checks do not expect, it cannot be amended or
  cancelled here. The error says that nothing was sent, and the broker's own app remains.
- The list can change between the read and the change.
- Not known: whether a partial change by the full remaining count behaves like a whole one, how long the open US list
  keeps an order, and whether the table (text) or the example (number) is right for US prices. Text is sent.
