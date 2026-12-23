# First live orders at Meritz · 2026-12-24

One authorized run for [ADR 0048](../decisions/0048-meritz-limit-orders.md) on Meritz's live server, from one Windows machine. Meritz has no
paper environment, so these were real orders. The maintainer approved this run and its exact orders beforehand. The instrument, sides,
prices, order numbers and account details are not recorded.

| Time (KST) | SDK commit | Orders |
| --- | --- | --- |
| 00:14:04 to 00:14:28, New York open | `cc4181c7e52dbf9b769ac15d671d4aef7b626a10` | Two US limit orders for one share each, one after the other, each cancelled at once |

The client was opened with `max_order_quantity=1` and a small `max_order_value_usd`. Both prices were far from the market.

## What happened

- **Both orders were accepted.** A price far from the market was not refused.
- **Each was in the open list on the first look**, with the side, the limit type, the status `정상`, one share ordered, one share left, the
  price that was sent, and the exchange `AMEX`.
- **The real rows passed the checks that a cancel makes first.** Both cancels were accepted on the first try.
- Afterwards the open list had no order with shares left, the fill list had no filled share, and the share count and sellable count of the
  account were as before.
- `fetch_open_orders(venue="US")` and `fetch_fills(venue="US")` therefore work on real answers. Both had no row of this instrument before the run.
- A code of an AMEX share ends in `AX`, as assumed.

No order, cancel or lookup had to be repeated.

## Not checked

KRX orders and lookups at Meritz, amendments, real or partial fills, orders of more than one share, NASDAQ and NYSE orders, a class share such as
BRK.B, a refusal, and a warning.
