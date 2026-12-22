"""Kiwoom paper account reads (ADR 0034) and order lookups (ADR 0035).

The token selects the account. No account number is sent, read or returned,
although each ka10075 row contains one.
"""

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from ktradelink._request_plan import QuotePlanUnavailable, _checked_symbol, _origin
from ktradelink._wire_json import parse_wire_json
from ktradelink.models import Balance, Fill, OpenOrder, Position

# 3: estimated deposits, 1: combined rows. The publisher plugin asks for the same.
_REQUESTS = {
    "fetch_balance": ("kt00001", {"qry_tp": "3"}),
    "fetch_positions": ("kt00018", {"qry_tp": "1", "dmst_stex_tp": "KRX"}),
    "fetch_open_orders": ("ka10075", {"all_stk_tp": "0", "trde_tp": "0", "stk_cd": "", "stex_tp": "1"}),
    "fetch_fills": ("ka10076", {"stk_cd": "", "qry_tp": "0", "sell_tp": "0", "ord_no": "",
                                "stex_tp": "1"}),
}
_ONE_SYMBOL = {"fetch_open_orders": "all_stk_tp", "fetch_fills": "qry_tp"}
_SIDES: dict[str | None, Literal["buy", "sell"]] = {"매수": "buy", "매도": "sell"}
AccountResult = Balance | tuple[Position, ...] | tuple[OpenOrder, ...] | tuple[Fill, ...]
_NUMBER = re.compile(r"[+-]?[0-9]{1,18}(?:\.[0-9]{1,8})?")
_WHOLE = re.compile(r"[+-]?[0-9]{1,18}")
_CODE = re.compile(r"[A-Z]?([0-9A-Z]{6})")


@dataclass(frozen=True, slots=True)
class AccountPlan:
    broker: str
    environment: str
    account_method: str
    symbol: str | None
    origin: str
    public_headers: tuple[tuple[str, str], ...]
    json_body: str
    method: str = "POST"
    path: str = "/api/dostk/acnt"
    query: tuple[tuple[str, str], ...] = ()


def plan_account(broker: str, environment: str, account_method: str,
                 symbol: str | None = None) -> AccountPlan:
    if ((broker, environment) != ("kiwoom", "paper") or type(account_method) is not str
            or account_method not in _REQUESTS):
        raise QuotePlanUnavailable("account route not enabled")
    api_id, body = _REQUESTS[account_method]
    if symbol is not None:
        if account_method not in _ONE_SYMBOL:
            raise QuotePlanUnavailable("account read takes no symbol")
        body = body | {"stk_cd": _checked_symbol(broker, symbol), _ONE_SYMBOL[account_method]: "1"}
    return AccountPlan(
        broker, environment, account_method, symbol, _origin(broker, environment),
        (("content-type", "application/json;charset=UTF-8"), ("api-id", api_id),
         ("cont-yn", "N"), ("next-key", "")),
        json.dumps(body, separators=(",", ":")),
    )


def _text(row: dict, field: str) -> str | None:
    """A missing, null or empty field is "not reported", never zero."""
    value = row.get(field)
    if value is None or value == "":
        return None
    if type(value) is not str:
        raise ValueError(f"{field}: InvalidType")
    return value


def _number(row: dict, field: str, *, price: bool = False) -> Decimal | None:
    text = _text(row, field)
    if text is None:
        return None
    if not _NUMBER.fullmatch(text):
        raise ValueError(f"{field}: InvalidNumber")
    number = Decimal(text)
    # A price sign is not part of the price (ADR 0031). Zero has no sign either.
    return number.copy_abs() if price or not number else number


def _whole(row: dict, field: str) -> int | None:
    text = _text(row, field)
    if text is None:
        return None
    if not _WHOLE.fullmatch(text):
        raise ValueError(f"{field}: InvalidNumber")
    return int(text)


def _need_text(row: dict, field: str) -> str:
    value = _text(row, field)
    if value is None:
        raise ValueError(f"{field}: MissingField")
    return value


def _need_whole(row: dict, field: str) -> int:
    value = _whole(row, field)
    if value is None:
        raise ValueError(f"{field}: MissingField")
    return value


def _rows(root: dict, field: str) -> list[dict]:
    rows = root.get(field)
    if type(rows) is not list:
        raise ValueError(f"{field}: MissingField")
    if any(type(row) is not dict for row in rows):
        raise ValueError(f"{field}: InvalidRow")
    return rows


def _position(plan: AccountPlan, row: dict) -> Position:
    code, quantity = _need_text(row, "stk_cd"), _need_whole(row, "rmnd_qty")
    match = _CODE.fullmatch(code)
    return Position(
        plan.broker, plan.environment, code, match[1] if match else None, _text(row, "stk_nm"),
        quantity, _whole(row, "trde_able_qty"),
        average_price=_number(row, "pur_pric", price=True), last=_number(row, "cur_prc", price=True),
        value=_number(row, "evlt_amt"), profit=_number(row, "evltv_prft"),
        profit_rate=_number(row, "prft_rt"),
    )


def _order_id(row: dict, field: str) -> str | None:
    """Digits as received. The publisher prints zeros when there is no original order."""
    text = _text(row, field)
    if text is not None and not (len(text) <= 20 and text.isascii() and text.isdigit()):
        raise ValueError(f"{field}: InvalidNumber")
    return None if text is None or not text.strip("0") else text


def _side(label: str | None) -> Literal["buy", "sell"] | None:
    """Exact labels with at most one sign. Anything else, such as 매수정정, stays None."""
    return _SIDES.get(label[1:] if label is not None and label[0] in "+-" else label)


def _identity(plan: AccountPlan, row: dict) -> tuple[
    str, str, str, str | None, str, str | None, str | None, Literal["buy", "sell"] | None,
    str | None, str | None, str | None,
]:
    """The fields that both order lookups share, in their common order."""
    number, code = _order_id(row, "ord_no"), _need_text(row, "stk_cd")
    if number is None:
        raise ValueError("ord_no: MissingField")
    match, label = _CODE.fullmatch(code), _text(row, "io_tp_nm")
    symbol = match[1] if match else None
    if plan.symbol not in (None, symbol):
        raise ValueError("stk_cd: SymbolMismatch")
    return (plan.broker, plan.environment, number, _order_id(row, "orig_ord_no"), code, symbol,
            _text(row, "stk_nm"), _side(label), label,
            _text(row, "trde_tp"), _text(row, "ord_stt"))


def _open_order(plan: AccountPlan, row: dict) -> OpenOrder:
    return OpenOrder(
        *_identity(plan, row), quantity=_whole(row, "ord_qty"),
        remaining=_need_whole(row, "oso_qty"), price=_number(row, "ord_pric", price=True),
        time=_text(row, "tm"),
    )


def _fill(plan: AccountPlan, row: dict) -> Fill:
    price = _number(row, "cntr_pric", price=True)
    if price is None:
        raise ValueError("cntr_pric: MissingField")
    return Fill(
        *_identity(plan, row), price=price, quantity=_need_whole(row, "cntr_qty"),
        order_quantity=_whole(row, "ord_qty"), remaining=_whole(row, "oso_qty"),
        commission=_number(row, "tdy_trde_cmsn"), tax=_number(row, "tdy_trde_tax"),
        order_time=_text(row, "ord_tm"),
    )


def decode_account(plan: AccountPlan, text: str) -> AccountResult:
    """Raise ValueError with a static ``"<field>: <Kind>"`` text, never a value."""
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    if plan.account_method == "fetch_positions":
        return tuple(_position(plan, row) for row in _rows(root, "acnt_evlt_remn_indv_tot"))
    if plan.account_method == "fetch_open_orders":
        return tuple(_open_order(plan, row) for row in _rows(root, "oso"))
    if plan.account_method == "fetch_fills":
        return tuple(_fill(plan, row) for row in _rows(root, "cntr"))
    deposit = _number(root, "entr")
    if deposit is None:
        raise ValueError("entr: MissingField")
    return Balance(
        plan.broker, plan.environment, deposit, deposit_d1=_number(root, "d1_entra"),
        deposit_d2=_number(root, "d2_entra"), orderable_amount=_number(root, "ord_alow_amt"),
        withdrawable_amount=_number(root, "pymn_alow_amt"),
    )
