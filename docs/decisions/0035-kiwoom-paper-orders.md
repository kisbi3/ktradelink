# ADR 0035 — Kiwoom paper orders

Proposed 2026-12-22 for [#17](https://github.com/kisbi3/ktradelink/issues/17).
The maintainer approved this scope before implementation. It adds the first
order sender, for the Kiwoom paper account only. [ADR 0001](0001-scope-and-architecture.md)
requires a dedicated safety review before order routing. The independent review
of this change has to be that review.

## Evidence

Read 2026-12-22:

- [Kiwoom-REST-API specification](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/_data/kiwoom_api_spec.json)
  and its [order examples](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/tree/9234fda16a6631588e210a608cabf66186dc40ef/examples/%EA%B5%AD%EB%82%B4%EC%A3%BC%EC%8B%9D/%EC%A3%BC%EB%AC%B8).
  Orders use `POST /api/dostk/ordr`, lookups use `POST /api/dostk/acnt`. Both list the paper
  origin. No request field takes an account number. Every response field is
  marked optional.
- [Kiwoom plugin](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/kw_runtime/normalize.py#L122-L135):
  a non-zero `return_code` with HTTP 200 means that the API refused the request. Its example is
  `{"return_code": 20, "return_msg": "[2000](RC4058:모의투자 장종료)"}`. Its
  [order guide](https://github.com/Kiwoom-Securities/Kiwoom-Plugin/blob/7dcf8218f2fc791082decd48932dfdc4276a769e/skills/kiwoom-order/SKILL.md)
  and skill text name `RC7006` and `RC9000` as requests that paper accounts refuse.

## Decision

| Method | API | Request |
| --- | --- | --- |
| `create_order(symbol, "buy", …)` | kt10000 | `ord_qty`, `ord_uv`, `trde_tp` 0 (limit) or 3 (market) |
| `create_order(symbol, "sell", …)` | kt10001 | same |
| `amend_order(order_id, symbol, quantity, price=…)` | kt10002 | `orig_ord_no`, `mdfy_qty`, `mdfy_uv` |
| `cancel_order(order_id, symbol, quantity)` | kt10003 | `orig_ord_no`, `cncl_qty` |
| `fetch_open_orders(symbol=None)` | ka10075 | `stex_tp=1` |
| `fetch_fills(symbol=None)` | ka10076 | `stex_tp=1` |

Every order carries `dmst_stex_tp=KRX`.

### Who can send

- `allow_orders=True` is a third opt-in after the two network options. It requires
  `allow_account=True`, because only the account can settle an unclear outcome.
- `connect` refuses it for everything except Kiwoom paper. The planner accepts no other
  broker or environment, and the transport rebuilds the exact request and refuses
  any difference in origin, path, API ID or body.
- `create_order` has no default order type. A limit order needs a price, a market
  order refuses one. Prices are whole won as `int` or `Decimal`. `float` is
  refused. Tick size, price limits and buying power are left to the broker.
- Share counts are explicit positive integers. The broker reads zero as "everything"
  in an amendment or cancellation. The SDK refuses zero.
- An amendment or cancellation needs a seven-digit `order_id`, the documented length of
  `orig_ord_no`. Any other length is refused before authentication and never padded or
  cut. The publisher's buy example prints a five-digit number. If the gateway ever returns
  one, the receipt keeps it, but that order can only be changed with the number shown by
  `fetch_open_orders` or in the broker's own application.

### One write, three outcomes

An order is written at most once. Nothing in the SDK repeats it, and a new
token is never followed by a second attempt.

1. **Accepted.** HTTP 200, the matching API ID, integer `return_code` 0 and a usable
   `ord_no` (1 to 20 digits, not all zero) give an `OrderReceipt`. The number stays a
   string with its zeros. A receipt is not a fill. If decoding finishes after `deadline_ms`, the receipt is still returned.
2. **Refused.** HTTP 200, the matching API ID, a non-zero integer `return_code` and no
   `ord_no` (missing, null or empty) raise `BrokerRejected` or a more specific existing error with
   stage `order`. Anything that failed before the write has delivery `NOT_SENT`.
3. **Unknown.** Everything else raises `OrderOutcomeUnknown`: a timeout or broken connection
   after the write began, every HTTP status other than 200 (including 401, 403, 429
   and 5xx), an unreadable body, another API ID, a success without a number, and
   a failure whose `ord_no` holds anything at all, even a malformed value or zeros.
   The caller has to look at open orders and fills.
   `recovery_hint` returns `check_open_orders_and_fills`.

A token failure keeps stage `token`. It means that the order was not written.
In `AsyncBrokerEngine` a worker fault or doubt becomes `OrderOutcomeUnknown` too. Cancelling an
await does not cancel an order. A process that dies or is interrupted during the call
leaves the same doubt with no exception to tell. The SDK stores no orders.

### Refusal codes

`detail` of a refused account or order request holds only `return_code`, the first
bracketed three-to-five-digit code and the first four-digit `RC` code, for example
`return_code: 20 [2000] RC4058`. The message is never copied. This narrows the rule
in [ADR 0017](0017-broker-body-error-mapping.md) for these requests, because an order refusal
without its code cannot be acted on. Known meanings:

| Code | Reason |
| --- | --- |
| `RC4058` | `broker_paper_market_closed` |
| `RC5006` | `broker_paper_account_not_for_orders` |
| `RC4091` | `broker_paper_account_ended` |
| `RC7006`, `RC9000` | `broker_paper_route_unsupported` |
| other | `order_refused_by_broker` |

`RC5006` and `RC4091` are in no Kiwoom document found. The paper server's own sentences explained them on
2026-12-23: a paper account only for the short-selling course (`모의투자 개인공매도이수전용 계좌입니다`), and paper
trading that has ended and needs a new application (`모의투자 종료된 계좌입니다`). An account opened for US paper
trading got the second answer to a KRX order.

Two more rules of ADR 0017 are widened from the publisher's
[wrapper handling](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/core/errors.py#L4-L38).
Quote code 3 with `[8031:` or `[8103:` now also drops the rejected token. Token code 2 or 3 with a
documented marker names its cause (wrong key, unregistered address, wrong environment).

### Lookups

- Values are kept as received. The sign in front of a price is dropped as in ADR 0031.
  Rows keep their order and are never merged. A row for another symbol on a filtered page
  rejects the page with `stk_cd: SymbolMismatch`.
- `side` is set only for the labels `매수` and `매도` with an optional sign. The original label is
  always kept.
- An original order number of all zeros means that there is none. The publisher
  documents this for ka10075. For ka10076 it is an assumption.
- Each ka10075 row contains the account number. It is not read, kept or shown.
- A continuation page raises `IncompleteAccountData` instead of returning part of a list.
- `OpenOrder` and `Fill` hide their fields in `repr`. `OrderReceipt` does not.

### Pacing

Orders have their own 334 ms interval, separate from quotes. A quote therefore never
causes a local refusal of a cancellation. Kiwoom's own limits are unchanged and
undocumented for this combination.

## Not established

- No KRX order has been accepted on any gateway. On 2026-12-23 three one-share limit buys on the paper
  server were refused because of the type of paper account. Each answered HTTP 200 with
  `return_code` 20 and no number, as the rules above expect, and the next reads showed no open order and no
  holding. Accepting, amending, cancelling and filling a KRX order are still tested with mocked HTTPS only.
- Whether a refused order can still answer HTTP 200 with a number, what an order
  timeout looks like, and the other refusal codes are unknown.
- Whether one ka10076 row is one execution or an order total, and which period it
  covers, is undocumented.
- Live orders, NXT and SOR routing, conditional order types, credit orders and
  idempotency keys are out of scope. Kiwoom documents no client order number, so the
  SDK cannot detect a duplicate that the caller sends.

[ADR 0041](0041-kiwoom-live-account-and-orders.md) later enabled the same orders for live accounts,
and [ADR 0045](0045-kiwoom-us-paper-orders.md) added US limit orders for the paper account.

The offline descriptions from [ADR 0029](0029-offline-account-and-order-interfaces.md) in `ktradelink.orders` are unchanged
and are not connected to this sender.
