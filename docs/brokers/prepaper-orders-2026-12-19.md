# Domestic cash-equity intentions and reported states

Checked 2026-12-19 KST for #58, based on #57. Proposed offline Python
contracts only. The module contains no order sender, payload builder,
account access, matching, balance calculations, automatic retry or storage.
Neither gateway environment has been verified. [ADR 0001](../decisions/0001-scope-and-architecture.md)
requires a dedicated safety review before any future routing.
The separate Kiwoom paper order methods are described in
[ADR 0035](../decisions/0035-kiwoom-paper-orders.md). They do not use these contracts.

## Local descriptions

`ktradelink.orders.OrderRef` pairs a caller-assigned opaque UUID with a
broker, environment, symbol and a single venue. The UUID has no broker
meaning. Use distinct UUIDs for different instructions, including an
amendment or cancellation of the same parent. The SDK cannot establish
uniqueness across descriptions or prevent duplicate broker submissions.
[ADR 0016](../decisions/0016-krx-symbol-grammar.md) supplies the local
symbol checks. Paper descriptions are restricted to KRX by local policy.
See [KIS notice K29](paper-environment-evidence-2026-11-05.md) and the
[Kiwoom mock guide](https://openapi.kiwoom.com/intro/mockInvestInfo)
(no visible revision) for their paper trading limitations.

The local identifier must be a `UUID` whose integer value is a plain Python
`int` from 1 through `2**128 - 1`. The SDK imposes no UUID version requirement.
Each intent, amendment or cancellation target, report and row projection
rechecks the supplied reference. An incomplete reference or invalid identifier
raises `InvalidParameter`. Invalid venue and symbol values use the same SDK
errors as `OrderRef` construction. These checks run before the SDK compares
identifiers or uses a venue to interpret a row. They apply at the time of
use and cannot establish which order a caller selected.

Each intention has a positive whole share count. A limit price is an exact
positive finite Decimal, preserved without tick or scale conversion.
Market and cancellation descriptions have no price. An amendment describes
a new order type and the number of shares affected. A cancellation names
a specific count. No zero sentinel, inferred remaining quantity, price
rounding, account eligibility or exchange-specific rule is applied.

```python
from decimal import Decimal
from uuid import uuid4
from ktradelink.orders import OrderIntent, OrderRef, OrderReport, OrderStatus

ref = OrderRef(broker="kis", environment="paper", venue="KRX",
               symbol="005930", local_id=uuid4())
intent = OrderIntent(ref=ref, action="buy", quantity=3,
                     order_type="limit", limit_price=Decimal("100.00"))
unresolved = OrderReport(ref=ref, status=OrderStatus.UNKNOWN)
assert unresolved.cumulative_filled is None
```

An `OrderReport` represents a single external observation. Use explicit
normalized statuses for received, partially filled, filled, amended,
cancelled or rejected only when the source establishes them. A confirmed
cancellation may still have earlier fills. Missing counts remain `None`.
An unknown delivery, timeout, HTTP error or successful inquiry alone cannot
establish the order outcome. Reconcile with the broker before taking any
further action. These values never authorize a replay.

## Offline field projections

The functions take individual scalar fields from a **pre-correlated,
sanitized row**. The caller must verify the source, order identity,
account, day, environment and venue independently. A matching short code
does not identify an order. Never pass full responses, credentials, order
numbers, branch identifiers or other personal data. These are projections
of selected fields, not network or wire decoders. For quantity fields the
local bounded subset accepts 1–20 ASCII decimal digits or explicit `None`.

| Broker | Local description | Evidence and limits for reported state |
| --- | --- | --- |
| KIS | Yes | Daily output1 quantity fields only. Status remains unknown. |
| Kiwoom REST | Yes | ka10075 oso receipt label and selected quantities only. |
| LS | Yes | No order report mapping. |
| DB | Yes | No order report mapping. |
| Toss | Yes | No order report mapping. |
| Meritz | Yes | No order report mapping. |

All six labels refer to an intent, without implying a supported read,
paper service or trading operation. See [the six-broker inventory, row 10](capability-inventory-2026-11-05.md)
for the existing separate operation survey. No broker capability row changes.

### KIS

Official SDK revision `f098dc73cd418042d74f3c09c8dc6b80ee50f6a0`.

- [Cash](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/order_cash/order_cash.py)
  and [amend/cancel](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/order_rvsecncl/order_rvsecncl.py)
  distinguish the original order and a remaining-quantity option.
  No single local UUID supplies this broker identity.
- [Status check](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/kis_auth.py)
  and [daily inquiry](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_ccld/inquire_daily_ccld.py)
  distinguish query success from output1 data. `kis_daily_report` requires
  `rt_cd` equal to the string `"0"`.
- [Daily checker](https://github.com/koreainvestment/open-trading-api/blob/f098dc73cd418042d74f3c09c8dc6b80ee50f6a0/examples_llm/domestic_stock/inquire_daily_ccld/chk_inquire_daily_ccld.py)
  names `pdno`, `ord_qty`, `tot_ccld_qty` and `rmn_qty`. Require the
  exact symbol. Retain ordered, cumulative filled and remaining counts.
  Even zero remaining shares cannot distinguish completion from cancellation.

### Kiwoom REST

Official SDK revision `9234fda16a6631588e210a608cabf66186dc40ef`.

- [Buy](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/examples/국내주식/주문/buy_domestic_stock.py),
  [sell](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/examples/국내주식/주문/sell_domestic_stock.py),
  [modify](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/examples/국내주식/주문/modify_domestic_stock_order.py)
  and [cancel](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/examples/국내주식/주문/cancel_domestic_stock_order.py)
  distinguish original references and operation-specific quantities.
  The local model intentionally excludes zero as a shorthand for all.
- [Client](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/kiwoom/core/client.py)
  and [unfilled example](https://github.com/Kiwoom-Securities/Kiwoom-REST-API/blob/9234fda16a6631588e210a608cabf66186dc40ef/examples/국내주식/계좌/get_domestic_unfilled_orders.py)
  show the top-level code and oso row names. `kiwoom_unfilled_report`
  requires the integer 0 for `return_code`, rejecting missing codes.
- [ka10075 response table](https://openapi.kiwoom.com/m/guide/apiguide/08/ka10075)
  (no visible revision) lists `stk_cd`, `stex_tp` (1 KRX, 2 NXT), `ord_qty`,
  `oso_qty` and the `ord_stt` label `접수`. Project that label to
  `RECEIVED` only. Other labels stay unknown. Reject aggregate venue
  and mismatches. Neither `cntr_qty` nor subtraction yields a documented
  cumulative filled count here. Leave it missing.

## Reproduction

Run `python -m pytest -q tests/test_order_intent.py tests/test_order_status_rows.py`
from the repository root with the SDK installed. All observations are synthetic.
