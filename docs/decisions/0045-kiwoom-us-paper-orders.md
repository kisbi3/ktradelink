# ADR 0045 — US orders and account reads on a Kiwoom paper account

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17). The maintainer approved
US orders for the paper account only. [ADR 0001](0001-scope-and-architecture.md) requires a dedicated
safety review before order routing. The independent review of this change has to be that review.

## Evidence

[Kiwoom-REST-API specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json),
read 2026-12-22. Every API below names the paper origin `https://mockapi.kiwoom.com`. None takes an account number.
The [reads](../brokers/kiwoom-us-reads-2026-12-22.md#account-reads) and all four
[orders](../brokers/kiwoom-us-reads-2026-12-22.md#orders) worked on the paper server on 2026-12-23, with one share of one symbol.

| Method with `venue=` | API | Request |
| --- | --- | --- |
| `create_order(…, "buy")` | ust20000 | `stex_tp`, `stk_cd`, `ord_qty`, `ord_uv`, `trde_tp` 00 |
| `create_order(…, "sell")` | ust20001 | same, with an empty `stop_pric` |
| `amend_order` | ust20002 | `orig_ord_no`, `stex_tp`, `stk_cd`, `mdfy_uv`, empty `stop_pric` |
| `cancel_order` | ust20003 | `orig_ord_no`, `stex_tp`, `stk_cd` |
| `fetch_balance` | ust21110 | empty |
| `fetch_positions` | ust21070 | `stex_tp`, `stk_cd` empty |
| `fetch_open_orders` | ust21050 | `slby_tp` 0, the others empty |
| `fetch_fills` | ust21510 | `slby_tp` 0, the others empty |

Orders use `POST /api/us/ordr`, reads `POST /api/us/acnt`.

## Decision

The rules of [ADR 0035](0035-kiwoom-paper-orders.md) apply: the same opt-ins, one write, three
outcomes, no retry, and a request that the transport rebuilds and compares. These points differ:

- **Paper only.** A live client raises `us_account_and_orders_paper_only` before anything is sent, even with
  `allow_live_orders=True`. The planner refuses it a second time.
- **Limit orders only.** Prices are dollars as `int` or `Decimal` with at most four decimals and 12
  characters. They are never rounded. `float` is refused. The publisher lists other order types, which stay out.
- **No share count to amend or cancel.** The broker has no such field, so either acts on everything left. The SDK
  refuses a count, because it could not be honored. The KRX methods still require one.
- **Order numbers have nine digits**, as in the publisher's examples. KRX numbers have seven, so a number of one market
  is refused for the other before anything is sent.
- **Exchange lookup.** `venue="US"` uses the lookup and cache of [ADR 0042](0042-us-quotes.md). It is a read that comes
  before the order. If it fails, the error has stage `order` and delivery `NOT_SENT`. A token failure keeps
  stage `token`. A named exchange skips the lookup, and the code is then sent as given.
  A lookup answer that announces another page, or whose page headers contradict each other, stops the order too,
  because another page could name another exchange.
- **Receipts** keep the caller's symbol and name the exchange that was sent. That pair is not always an order: `BRK.B`
  with `NYSE` is sent as given, while Kiwoom knows `BRKb`. To amend or cancel, use `venue="US"` again, or the
  exchange with the broker's own code from the open orders.
- **Cash** is a list with one row per currency. An answer with more pages is refused, as for the other US lists.
- **Reads take `venue="US"` only and no symbol.** Rows carry the broker's own code, such as `BRKb`, and `currency="USD"`.
  A row in another currency rejects the whole list. The balance is the single USD row, and the other currencies are not returned.
  Without a USD row the error detail is `result_list: NoDollarRow`. The publisher does not say that this means zero.
- **Fills** leave out rows with zero filled shares, because ust21510 lists all orders of the day.
- **`result_lsit`.** The specification's table says `result_list`, and the ust21510 example `result_lsit`. Either is read. Both
  at once is an error.
- **Pacing.** Orders and account reads each have their own 1.2 s interval, the one that the US quote routes needed.
  A quote never blocks an order, but two US orders have to be 1.2 s apart.

## Not established

- Partial fills, and rows for several positions.
- What a refusal or an order outside the regular session looks like.
- The time zone of `ord_time`. The observed values fit Korean time. When the broker's trading day starts and ends is unknown.
- Whether a refusal uses the same codes as a KRX order. Unknown codes give `order_refused_by_broker`.
- Live orders, market and conditional types, reserved orders, day-time trading and other brokers are out of scope.
