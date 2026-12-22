# ADR 0041 — Kiwoom live account and orders

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer asked
for live balance reads and live orders. Extends [ADR 0034](0034-kiwoom-paper-account-reads.md) and
[ADR 0035](0035-kiwoom-paper-orders.md) to the live environment.
[ADR 0001](0001-scope-and-architecture.md) requires a dedicated safety review before order routing.
The independent review of this change has to be that review for real money.

## Evidence

The [Kiwoom-REST-API specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json),
read 2026-12-22, gives one path and one request format per API and two origins:
`https://api.kiwoom.com` for live and `https://mockapi.kiwoom.com` for paper. This holds for kt00001,
kt00018, ka10075, ka10076 and kt10000 to kt10003.

## Decision

- `fetch_balance`, `fetch_positions`, `fetch_open_orders` and `fetch_fills` work for a live account
  with `allow_account=True`. Requests, decoding and errors are those of ADR 0034 and 0035.
- `create_order`, `amend_order` and `cancel_order` work for a live account with `allow_account=True`,
  `allow_orders=True` **and `allow_live_orders=True`**.
- **One changed word never sends real money.** `allow_orders=True` on `"live"` without the third
  option stops with `live_orders_not_acknowledged`. The third option on `"paper"`, or without
  `allow_orders`, stops too, so it cannot sit unnoticed in a paper program.
- Every rule of ADR 0035 stays: at most one write, no retry, three outcomes, `KRX` only, explicit
  share counts and order types, and an unclear answer raises `OrderOutcomeUnknown`.
- The transport rebuilds the request for its own environment. A paper plan cannot reach the live
  origin, and a live plan cannot reach the paper origin.
- Meritz and all other brokers still have no order route. [ADR 0048](0048-meritz-limit-orders.md) later adds one for Meritz.

## Limits

- The SDK does not limit order value, share count, loss or the number of orders. It does not check
  the price against the market. The caller has to.
  [ADR 0049](0049-order-limits.md) later adds optional caps on one order.
- An account without cash can still sell what it holds.
- Reasons named `broker_paper_...` come from messages seen for paper accounts. Other refusals are
  `order_refused_by_broker` with the broker's short codes in `detail`.
- Live account reads were [accepted once](../brokers/kiwoom-paper-reads-2026-12-22.md#live-server-2201-and-2204-kst). Their values were
  not compared with the broker's screen. No live order has been made. The first live order needs its
  own approval that names the instrument, side, share count and price.
