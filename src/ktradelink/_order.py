"""Kiwoom cash orders, kt10000 to kt10003 (ADR 0035 for paper, 0041 for live),
and US limit orders on paper, ust20000 to ust20003 (ADR 0045).

Plans and receipts only. The public client owns the send and its outcome.
"""

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, cast

from ktradelink._request_plan import QuotePlanUnavailable, _checked_symbol, _origin
from ktradelink._wire_json import parse_wire_json
from ktradelink.models import OrderReceipt
from ktradelink.models._validation import US_VENUES

_API_IDS = {"buy": "kt10000", "sell": "kt10001", "amend": "kt10002", "cancel": "kt10003"}
_US_API_IDS = {"buy": "ust20000", "sell": "ust20001", "amend": "ust20002", "cancel": "ust20003"}
US_EXCHANGES = {"NASDAQ": "ND", "NYSE": "NY", "AMEX": "NA"}
_TYPES = {"limit": "0", "market": "3"}
MAX_AMOUNT = 10**12 - 1  # Twelve digits in every documented quantity and price field.
# Read side: keep any plausible number. Write side: orig_ord_no is documented as seven digits.
_RECEIVED_ID = re.compile(r"(?!0+\Z)[0-9]{1,20}")
ORDER_ID = re.compile(r"(?!0+\Z)[0-9]{7}")
US_ORDER_ID = re.compile(r"(?!0+\Z)[0-9]{9}")
_US_CODE = re.compile(r"[A-Z][A-Za-z0-9._/-]{0,11}")
assert US_EXCHANGES.keys() == US_VENUES


@dataclass(frozen=True, slots=True, repr=False)
class OrderPlan:
    broker: str
    environment: str
    action: str
    symbol: str
    quantity: int | None
    price: int | Decimal | None
    order_type: str | None
    order_id: str | None
    origin: str
    public_headers: tuple[tuple[str, str], ...]
    json_body: str
    method: str = "POST"
    path: str = "/api/dostk/ordr"
    query: tuple[tuple[str, str], ...] = ()
    venue: str = "KRX"


def whole_won(price: object) -> int | None:
    """A positive whole amount from ``int`` or ``Decimal``, else ``None``. Never round."""
    if type(price) is Decimal and price.is_finite() and price == price.to_integral_value():
        price = int(price)
    return price if type(price) is int and 0 < price <= MAX_AMOUNT else None


def dollars(price: object) -> str | None:
    """A positive ``int`` or ``Decimal`` with at most four decimals, as text. Never round."""
    if type(price) is int:
        price = Decimal(price)
    if type(price) is not Decimal or not price.is_finite() or price <= 0:
        return None
    # Read the digits themselves. Decimal arithmetic would depend on the caller's
    # precision and traps.
    _, numbers, exponent = price.as_tuple()
    digits = "".join(map(str, numbers)).rstrip("0")
    places = cast(int, exponent) + len(numbers) - len(digits)
    if not -4 <= places <= 12 or len(digits) > 12:
        return None
    if places >= 0:
        text = digits + "0" * places
    else:
        digits = digits.rjust(1 - places, "0")
        text = f"{digits[:places]}.{digits[places:]}"
    return text if len(text) <= 12 else None


def _plan_us_order(
    broker: str, environment: str, action: str, symbol: str, quantity: int | None,
    price: int | Decimal | None, order_type: str | None, order_id: str | None, venue: str,
) -> OrderPlan:
    if environment != "paper" or venue not in US_EXCHANGES:
        raise QuotePlanUnavailable("order route not enabled")
    if type(symbol) is not str or not _US_CODE.fullmatch(symbol):
        raise QuotePlanUnavailable("invalid US symbol")
    new = action in ("buy", "sell")
    if order_type != ("limit" if new else None):
        raise QuotePlanUnavailable("invalid order type")
    # The broker takes no count to amend or cancel: it changes everything left.
    if (type(quantity) is not int or not 0 < quantity <= MAX_AMOUNT) if new else quantity is not None:
        raise QuotePlanUnavailable("invalid order quantity")
    text = dollars(price)
    if (price is not None) if action == "cancel" else text is None:
        raise QuotePlanUnavailable("invalid order price")
    if (order_id is not None) if new else (
        type(order_id) is not str or not US_ORDER_ID.fullmatch(order_id)
    ):
        raise QuotePlanUnavailable("invalid order number")
    body: dict[str, str] = {"stex_tp": US_EXCHANGES[venue], "stk_cd": symbol}
    if new:
        body |= {"ord_qty": str(quantity), "ord_uv": cast(str, text), "trde_tp": "00"}
    else:
        body["orig_ord_no"] = cast(str, order_id)
        if action == "amend":
            body["mdfy_uv"] = cast(str, text)
    if action in ("sell", "amend"):
        body["stop_pric"] = ""
    return OrderPlan(
        broker, environment, action, symbol, quantity, price, order_type, order_id,
        _origin(broker, environment),
        (("content-type", "application/json;charset=UTF-8"), ("api-id", _US_API_IDS[action]),
         ("cont-yn", "N"), ("next-key", "")),
        json.dumps(body, separators=(",", ":")), path="/api/us/ordr", venue=venue,
    )


def plan_order(
    broker: str, environment: str, action: str, symbol: str, *, quantity: int | None,
    price: int | Decimal | None = None, order_type: str | None = None,
    order_id: str | None = None, venue: str = "KRX",
) -> OrderPlan:
    if (broker != "kiwoom" or environment not in ("paper", "live") or type(action) is not str
            or action not in _API_IDS):
        raise QuotePlanUnavailable("order route not enabled")
    if venue != "KRX":
        return _plan_us_order(broker, environment, action, symbol, quantity, price, order_type,
                              order_id, venue)
    code = _checked_symbol(broker, symbol)
    if type(quantity) is not int or not 0 < quantity <= MAX_AMOUNT:
        raise QuotePlanUnavailable("invalid order quantity")
    new = action in ("buy", "sell")
    if (order_type not in _TYPES) if new else (order_type is not None):
        raise QuotePlanUnavailable("invalid order type")
    if order_type == "limit" or action == "amend":
        if type(price) is not int or whole_won(price) is None:
            raise QuotePlanUnavailable("invalid order price")
    elif price is not None:
        raise QuotePlanUnavailable("unexpected order price")
    if (order_id is not None) if new else (
        type(order_id) is not str or not ORDER_ID.fullmatch(order_id)
    ):
        raise QuotePlanUnavailable("invalid order number")
    body: dict[str, str] = {"dmst_stex_tp": "KRX"}
    if new:
        body |= {"stk_cd": code, "ord_qty": str(quantity),
                 "ord_uv": "" if price is None else str(price),
                 "trde_tp": _TYPES[cast(str, order_type)], "cond_uv": ""}
    else:
        body |= {"orig_ord_no": cast(str, order_id), "stk_cd": code}
        body |= ({"mdfy_qty": str(quantity), "mdfy_uv": str(price), "mdfy_cond_uv": ""}
                 if action == "amend" else {"cncl_qty": str(quantity)})
    return OrderPlan(
        broker, environment, action, code, quantity, price, order_type, order_id,
        _origin(broker, environment),
        (("content-type", "application/json;charset=UTF-8"), ("api-id", _API_IDS[action]),
         ("cont-yn", "N"), ("next-key", "")),
        json.dumps(body, separators=(",", ":")),
    )


def decode_receipt(plan: OrderPlan, text: str) -> OrderReceipt:
    """Read the order number of an accepted instruction, exactly as received."""
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    number = root.get("ord_no")
    if number is None or number == "":
        raise ValueError("ord_no: MissingField")
    if type(number) is not str or not _RECEIVED_ID.fullmatch(number):
        raise ValueError("ord_no: InvalidNumber")
    # Never lose an accepted order's number over an optional field.
    original = root.get("base_orig_ord_no")
    if type(original) is not str or not _RECEIVED_ID.fullmatch(original):
        original = None
    return OrderReceipt(
        plan.broker, plan.environment,
        cast(Literal["buy", "sell", "amend", "cancel"], plan.action), plan.symbol, number, original,
        plan.venue,
    )


def names_an_order(text: str) -> bool:
    """Whether a failure answer carries anything in ``ord_no``, however malformed."""
    try:
        root = parse_wire_json(text)
    except (ValueError, TypeError, RecursionError):
        return False
    return type(root) is dict and root.get("ord_no") not in (None, "")
