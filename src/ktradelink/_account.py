"""Kiwoom paper account reads, kt00001 and kt00018 (ADR 0034).

The token selects the account. No account number is sent, read or returned.
"""

import json
import re
from dataclasses import dataclass
from decimal import Decimal

from ktradelink._request_plan import QuotePlanUnavailable, _origin
from ktradelink._wire_json import parse_wire_json
from ktradelink.models import Balance, Position

# 3: estimated deposits, 1: combined rows. The publisher plugin asks for the same.
_REQUESTS = {
    "fetch_balance": ("kt00001", {"qry_tp": "3"}),
    "fetch_positions": ("kt00018", {"qry_tp": "1", "dmst_stex_tp": "KRX"}),
}
_NUMBER = re.compile(r"[+-]?[0-9]{1,18}(?:\.[0-9]{1,8})?")
_WHOLE = re.compile(r"[+-]?[0-9]{1,18}")
_CODE = re.compile(r"[A-Z]?([0-9A-Z]{6})")


@dataclass(frozen=True, slots=True)
class AccountPlan:
    broker: str
    environment: str
    account_method: str
    origin: str
    public_headers: tuple[tuple[str, str], ...]
    json_body: str
    method: str = "POST"
    path: str = "/api/dostk/acnt"
    query: tuple[tuple[str, str], ...] = ()


def plan_account(broker: str, environment: str, account_method: str) -> AccountPlan:
    if ((broker, environment) != ("kiwoom", "paper") or type(account_method) is not str
            or account_method not in _REQUESTS):
        raise QuotePlanUnavailable("account route not enabled")
    api_id, body = _REQUESTS[account_method]
    return AccountPlan(
        broker, environment, account_method, _origin(broker, environment),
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


def _position(plan: AccountPlan, row: object) -> Position:
    if type(row) is not dict:
        raise ValueError("acnt_evlt_remn_indv_tot: InvalidRow")
    code, quantity = _text(row, "stk_cd"), _whole(row, "rmnd_qty")
    if code is None:
        raise ValueError("stk_cd: MissingField")
    if quantity is None:
        raise ValueError("rmnd_qty: MissingField")
    match = _CODE.fullmatch(code)
    return Position(
        plan.broker, plan.environment, code, match[1] if match else None, _text(row, "stk_nm"),
        quantity, _whole(row, "trde_able_qty"),
        average_price=_number(row, "pur_pric", price=True), last=_number(row, "cur_prc", price=True),
        value=_number(row, "evlt_amt"), profit=_number(row, "evltv_prft"),
        profit_rate=_number(row, "prft_rt"),
    )


def decode_account(plan: AccountPlan, text: str) -> Balance | tuple[Position, ...]:
    """Raise ValueError with a static ``"<field>: <Kind>"`` text, never a value."""
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    if plan.account_method == "fetch_positions":
        rows = root.get("acnt_evlt_remn_indv_tot")
        if type(rows) is not list:
            raise ValueError("acnt_evlt_remn_indv_tot: MissingField")
        return tuple(_position(plan, row) for row in rows)
    deposit = _number(root, "entr")
    if deposit is None:
        raise ValueError("entr: MissingField")
    return Balance(
        plan.broker, plan.environment, deposit, deposit_d1=_number(root, "d1_entra"),
        deposit_d2=_number(root, "d2_entra"), orderable_amount=_number(root, "ord_alow_amt"),
        withdrawable_amount=_number(root, "pymn_alow_amt"),
    )
