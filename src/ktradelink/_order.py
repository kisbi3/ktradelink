"""Kiwoom cash orders, kt10000 to kt10003 (ADR 0035 for paper, 0041 for live),
US limit orders on paper, ust20000 to ust20003 (ADR 0045), and Meritz limit
orders on a live account, KRX and US (ADR 0048).

Plans and receipts only. The public client owns the send and its outcome.
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction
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
MERITZ_ORDER_ID = re.compile("[1-9][0-9]{0,10}")
MERITZ_VENDORS = {"NASDAQ": "0537", "NYSE": "0321", "AMEX": "0066"}
_MERITZ_LEAVES = {"buy": "buy", "sell": "sell", "amend": "modify", "cancel": "cancel"}
_ORDER_DAY = re.compile("20[0-9]{6}")
# Published separately for each market. Any other value proves nothing.
_KRX_WARNING, _US_WARNING = re.compile("[1-9a-h]"), re.compile("[1-3]")


class OrderNotAccepted(Exception):
    """Meritz held the order back behind a warning. The publisher: it was not accepted."""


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
    day: str | None = None  # The order date a Meritz US change has to name.


def order_id_known(broker: str, venue: str, order_id: object) -> bool:
    form = MERITZ_ORDER_ID if broker == "meritz" else ORDER_ID if venue == "KRX" else US_ORDER_ID
    return type(order_id) is str and form.fullmatch(order_id) is not None


def is_order_day(day: object) -> bool:
    """A real calendar date as ``YYYYMMDD``."""
    if type(day) is not str or not _ORDER_DAY.fullmatch(day):
        return False
    try:
        date(int(day[:4]), int(day[4:6]), int(day[6:]))
    except ValueError:
        return False
    return True


def whole_won(price: object) -> int | None:
    """A positive whole amount from ``int`` or ``Decimal``, else ``None``. Never round."""
    if (type(price) is Decimal and price.is_finite() and 0 < price <= MAX_AMOUNT
            and price == price.to_integral_value()):  # In range first: 1E+999999 is a long int.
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


@dataclass(frozen=True, slots=True)
class OrderLimits:
    """The caller's own caps on one order, compared before anything is sent (ADR 0049)."""

    quantity: int | None = None
    won: int | None = None
    usd: Decimal | None = None

    def refusal(self, action: str, venue: str, quantity: int | None,
                price: int | Decimal | None) -> str | None:
        """Why this order may not be sent, or ``None``. What cannot be compared is refused."""
        valued = self.won is not None or self.usd is not None
        if action == "cancel" or self.quantity is None and not valued:
            return None
        if quantity is None:
            return "order_limit_needs_share_count"
        if self.quantity is not None and quantity > self.quantity:
            return "order_quantity_above_limit"
        if not valued:
            return None
        limit = self.won if venue == "KRX" else self.usd
        if limit is None:
            return "order_value_limit_missing_for_currency"
        if price is None:
            return "market_order_value_unknown"
        # Fractions: a Decimal product could be rounded down to the limit.
        return "order_value_above_limit" if Fraction(price) * quantity > Fraction(limit) else None


def order_limits(quantity: object, won: object, usd: object) -> OrderLimits | None:
    """Checked limits, or ``None`` if one of them is not a usable amount. Never rounded."""
    if quantity is not None and (type(quantity) is not int or not 0 < quantity <= MAX_AMOUNT):
        return None
    amount, text = whole_won(won), dollars(usd)
    if won is not None and amount is None or usd is not None and text is None:
        return None
    return OrderLimits(cast(int | None, quantity), amount, None if text is None else Decimal(text))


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


def _plan_meritz_order(
    environment: str, action: str, symbol: str, quantity: int | None,
    price: int | Decimal | None, order_type: str | None, order_id: str | None, venue: str,
    day: str | None,
) -> OrderPlan:
    """Limit orders only. ``warn_cnfr_yn`` is always N: a warning is never confirmed here."""
    new, domestic = action in ("buy", "sell"), venue == "KRX"
    if environment != "live" or not (domestic or venue in MERITZ_VENDORS or venue == "US" and not new):
        raise QuotePlanUnavailable("order route not enabled")
    if order_type != ("limit" if new else None):
        raise QuotePlanUnavailable("invalid order type")
    if quantity is None:
        if not (domestic and action == "cancel"):
            raise QuotePlanUnavailable("invalid order quantity")
    elif type(quantity) is not int or not 0 < quantity <= MAX_AMOUNT:
        raise QuotePlanUnavailable("invalid order quantity")
    if (order_id is not None) if new else not order_id_known("meritz", venue, order_id):
        raise QuotePlanUnavailable("invalid order number")
    if (day is not None) if new or domestic else not is_order_day(day):
        raise QuotePlanUnavailable("invalid order date")
    number = int(order_id) if order_id is not None else 0
    body: dict[str, object]
    if domestic:
        code, path = _checked_symbol("meritz", symbol), "/trading/v1/orders/"
        if (price is not None) if action == "cancel" else (
                type(price) is not int or whole_won(price) is None):
            raise QuotePlanUnavailable("invalid order price")
        body = {"iscd": "A" + code}
        if action != "cancel":
            body["oder_unpr"] = price
        if quantity is not None:
            body["odqt"] = quantity
        # On a cancel this would have to repeat the type of the original, which may come
        # from another app. The publisher allows leaving it out.
        if action != "cancel":
            body["oder_cls_code"] = "01"
        # A named count is always a part, so nothing beyond it is ever changed.
        body |= {"oder_cond_cls_code": "0", "orgl_oder_no": number,
                 "whol_rctf_cncl_yn": "Y" if quantity is None else "N", "warn_cnfr_yn": "N",
                 "exch_kind_code": "01"}
    else:
        code, path = symbol, "/trading/v1/overseas/orders/"
        if type(symbol) is not str or not _US_CODE.fullmatch(symbol):
            raise QuotePlanUnavailable("invalid US symbol")
        text = dollars(price)
        if (price is not None) if action == "cancel" else text is None:
            raise QuotePlanUnavailable("invalid order price")
        body = ({"ovrs_stck_symb_iscd": symbol, "ovrs_exch_vndr_idno": MERITZ_VENDORS[venue]} if new
                else {"oder_date": day, "orgl_oder_no": number})
        body |= {"oder_cls_code": "01", "odqt": quantity}
        if text is not None:
            body |= {"oder_cond_cls_code": "0", "ovrs_stck_oder_prc": text}
        body["warn_cnfr_yn"] = "N"
    return OrderPlan(
        "meritz", environment, action, code, quantity, price, order_type, order_id,
        _origin("meritz", environment), (("content-type", "application/json; charset=utf-8"),),
        json.dumps(body, separators=(",", ":")), path=path + _MERITZ_LEAVES[action], venue=venue,
        day=day,
    )


def plan_order(
    broker: str, environment: str, action: str, symbol: str, *, quantity: int | None,
    price: int | Decimal | None = None, order_type: str | None = None,
    order_id: str | None = None, venue: str = "KRX", day: str | None = None,
) -> OrderPlan:
    if broker == "meritz" and type(action) is str and action in _MERITZ_LEAVES:
        return _plan_meritz_order(environment, action, symbol, quantity, price, order_type,
                                  order_id, venue, day)
    if day is not None:
        raise QuotePlanUnavailable("order takes no date")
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


def _meritz_receipt(plan: OrderPlan, root: dict) -> OrderReceipt:
    data = root.get("data")
    if type(data) is not dict:
        raise ValueError("data: MissingField")
    number, warning = data.get("oder_no"), data.get("warn_cls_code")
    if warning != "0":
        published = _KRX_WARNING if plan.venue == "KRX" else _US_WARNING
        if (type(warning) is str and published.fullmatch(warning)
                and number in (None, 0, "") and type(number) is not bool):
            raise OrderNotAccepted(f"warn_cls_code: {warning}")
        raise ValueError("warn_cls_code: UnclearWarning")
    if type(number) is not int or not 0 < number < 10**11:
        raise ValueError("oder_no: InvalidNumber")
    return OrderReceipt(
        plan.broker, plan.environment,
        cast(Literal["buy", "sell", "amend", "cancel"], plan.action), plan.symbol, str(number), None,
        plan.venue,
    )


def decode_receipt(plan: OrderPlan, text: str) -> OrderReceipt:
    """Read the order number of an accepted instruction, exactly as received."""
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    if plan.broker == "meritz":
        return _meritz_receipt(plan, root)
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
