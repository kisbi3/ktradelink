# ADR 0049 — Optional caps on one order

Proposed 2026-12-23 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked for order limits before the
first live order. Extends [ADR 0035](0035-kiwoom-paper-orders.md), [0041](0041-kiwoom-live-account-and-orders.md),
[0045](0045-kiwoom-us-paper-orders.md) and [0048](0048-meritz-limit-orders.md).

## Decision

- `connect`, `open_broker` and `add_broker` of both engines take `max_order_quantity` (shares), `max_order_value` (won) and
  `max_order_value_usd` (dollars, at most four decimals). They need `allow_orders=True`. All are off by default, on paper and live.
- The dollar cap is written with at most 12 characters, like an order price. `Decimal("10000000.0001")` is `invalid_order_limit`.
- They are the caller's numbers. The SDK has no opinion of its own on what is too much and no default cap.
- The value is limit price times share count, compared exactly. Equal to the cap is allowed.
- The check sits where every order is written, for every broker. A new US order is also checked before its exchange is looked up.
- New orders and amendments are checked. **Cancels never are**, so a cap cannot trap an open order.
- **What cannot be compared is refused:** a market order under a value cap, an order in a currency without a cap while the other
  currency has one, and a US amendment at Kiwoom, whose request carries no share count.
- A refused order raises `InvalidParameter` with `NOT_SENT`.

## Limits

- One order at a time. Repeated orders, daily totals, open positions and losses are not counted.
- Fees and taxes are not included. A sell is valued like a buy.
- An amendment is valued by the shares it changes, not by the whole original order.
- The caps live in this process. Other programs with the same key are not limited.
