"""Kiwoom account reads (ADR 0034, 0041), order lookups (ADR 0035), Meritz live
account reads (ADR 0038, 0046) and US reads of a Kiwoom paper account (ADR 0045).

The token selects the account. No account number is sent, read or returned,
although each ka10075 row contains one.
"""

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from ktradelink._daily_history import DailyContinuation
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
_US_REQUESTS: dict[str, tuple[str, dict[str, str]]] = {
    "fetch_balance": ("ust21110", {}),
    "fetch_positions": ("ust21070", {"stex_tp": "", "stk_cd": ""}),
    "fetch_open_orders": ("ust21050", {"ord_dt": "", "slby_tp": "0", "stex_tp": "", "stk_cd": ""}),
    "fetch_fills": ("ust21510", {"slby_tp": "0", "stex_tp": "", "stk_cd": ""}),
}
_MERITZ_REQUESTS: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "fetch_balance": ("/accounts/v1/me/deposit", ()),
    "fetch_positions": ("/accounts/v1/me/holdings", (("nthn_rmnd_incu_yn", "N"),)),
}
# N: without the won and other currencies that integrated margin would count as dollars.
_MERITZ_US_REQUESTS: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "fetch_balance": ("/trading/v1/overseas/orders/estimate", (("intg_marg_iqry_yn", "N"),)),
    "fetch_positions": ("/accounts/v1/me/overseas/holdings", ()),
}
_MERITZ_NO_DATA = ("5820", "5822")
_ONE_SYMBOL = {"fetch_open_orders": "all_stk_tp", "fetch_fills": "qry_tp"}
_SIDES: dict[str | None, Literal["buy", "sell"]] = {
    "매수": "buy", "매도": "sell", "매수정정": "buy", "매도정정": "sell",
}
AccountResult = Balance | tuple[Position, ...] | tuple[OpenOrder, ...] | tuple[Fill, ...]
# Kiwoom leaves out the zero before the point in some US amounts, as in "-.0346".
_NUMBER = re.compile(r"[+-]?(?:[0-9]{1,18}(?:\.[0-9]{1,8})?|\.[0-9]{1,8})")
_WHOLE = re.compile(r"[+-]?[0-9]{1,18}")
_SHARES = re.compile(r"[+-]?(?:[0-9]{1,18}(?:\.[0-9]{1,10})?|\.[0-9]{1,10})")
_CODE = re.compile(r"[A-Z]?([0-9A-Z]{6})")


@dataclass(frozen=True, slots=True)
class AccountPlan:
    broker: str
    environment: str
    account_method: str
    symbol: str | None
    origin: str
    public_headers: tuple[tuple[str, str], ...]
    json_body: str | None
    method: str = "POST"
    path: str = "/api/dostk/acnt"
    query: tuple[tuple[str, str], ...] = ()
    venue: str = "KRX"


def plan_account(broker: str, environment: str, account_method: str,
                 symbol: str | None = None, *, venue: str = "KRX") -> AccountPlan:
    if (broker, environment, venue) == ("meritz", "live", "US"):
        if type(account_method) is not str or account_method not in _MERITZ_US_REQUESTS:
            raise QuotePlanUnavailable("account route not enabled")
        if symbol is not None:
            raise QuotePlanUnavailable("account read takes no symbol")
        path, query = _MERITZ_US_REQUESTS[account_method]
        return AccountPlan(broker, environment, account_method, None,
                           _origin(broker, environment), (), None, "GET", path, query, venue)
    if venue != "KRX":
        if ((broker, environment, venue) != ("kiwoom", "paper", "US") or symbol is not None
                or type(account_method) is not str or account_method not in _US_REQUESTS):
            raise QuotePlanUnavailable("account route not enabled")
        api_id, body = _US_REQUESTS[account_method]
        return AccountPlan(
            broker, environment, account_method, None, _origin(broker, environment),
            (("content-type", "application/json;charset=UTF-8"), ("api-id", api_id),
             ("cont-yn", "N"), ("next-key", "")),
            json.dumps(body, separators=(",", ":")), path="/api/us/acnt", venue=venue,
        )
    if (broker, environment) == ("meritz", "live"):
        if type(account_method) is not str or account_method not in _MERITZ_REQUESTS:
            raise QuotePlanUnavailable("account route not enabled")
        if symbol is not None:
            raise QuotePlanUnavailable("account read takes no symbol")
        path, query = _MERITZ_REQUESTS[account_method]
        return AccountPlan(broker, environment, account_method, None,
                           _origin(broker, environment), (), None, "GET", path, query)
    if (broker != "kiwoom" or environment not in ("paper", "live") or type(account_method) is not str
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


def _meritz_number(row: dict, field: str) -> Decimal | None:
    """Meritz sends most amounts as JSON integers and unit prices as text."""
    value = row.get(field)
    if type(value) is int:
        if abs(value) >= 10**19:
            raise ValueError(f"{field}: InvalidNumber")
        return Decimal(value)
    return _number(row, field)


def _meritz_whole(row: dict, field: str) -> int | None:
    value = row.get(field)
    if type(value) is int:
        if abs(value) >= 10**19:
            raise ValueError(f"{field}: InvalidNumber")
        return value
    return _whole(row, field)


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


def _is_domestic(row: dict) -> bool:
    """Overseas prices are in another currency, so an unclear row fails the whole answer."""
    kind = _need_text(row, "pros_trgt_cls_code")
    if kind not in ("1", "J"):
        raise ValueError("pros_trgt_cls_code: InvalidValue")
    return kind == "1"


def _meritz_position(plan: AccountPlan, row: dict) -> Position:
    code, quantity = _need_text(row, "iscd"), _meritz_whole(row, "rmnd_qty")
    if quantity is None:
        raise ValueError("rmnd_qty: MissingField")
    match = _CODE.fullmatch(code)
    return Position(
        plan.broker, plan.environment, code, match[1] if match else None, _text(row, "isnm"),
        quantity, None,  # The publisher reports no sellable quantity.
        average_price=_meritz_number(row, "byng_unpr"), last=_meritz_number(row, "psnt_prc"),
        value=_meritz_number(row, "vltn_amt"), profit=_meritz_number(row, "vltn_prls_amt"),
        profit_rate=_meritz_number(row, "ert"),
    )


def _decode_meritz(plan: AccountPlan, root: dict) -> AccountResult:
    if plan.account_method == "fetch_positions":
        if root.get("data") is None and root.get("rsp_cd") in _MERITZ_NO_DATA:
            return ()
        return tuple(_meritz_position(plan, row) for row in _rows(root, "data")
                     if _is_domestic(row))
    data = root.get("data")
    if type(data) is not dict:
        raise ValueError("data: MissingField")
    deposit = _meritz_number(data, "tfam")
    if deposit is None:
        raise ValueError("tfam: MissingField")
    return Balance(
        plan.broker, plan.environment, deposit, deposit_d1=_meritz_number(data, "d1_aft_tfam"),
        deposit_d2=_meritz_number(data, "d2_aft_tfam"),
        orderable_amount=_meritz_number(data, "oder_able_cash_amt"),
        withdrawable_amount=_meritz_number(data, "drng_able_amt"),
    )


def _meritz_shares(row: dict, field: str) -> int | Decimal | None:
    """Text with ten decimals. Whole counts become ``int``, a fractional holding stays exact."""
    text = _text(row, field)
    if text is None:
        return None
    if not _SHARES.fullmatch(text):
        raise ValueError(f"{field}: InvalidNumber")
    count = Decimal(text)
    return int(count) if count == count.to_integral_value() else count


def _meritz_us_position(plan: AccountPlan, row: dict) -> Position:
    quantity = _meritz_shares(row, "rmnd_dqty")
    if quantity is None:
        raise ValueError("rmnd_dqty: MissingField")
    return Position(
        plan.broker, plan.environment, _need_text(row, "iscd"), _text(row, "ovrs_stck_symb_iscd"),
        _text(row, "isnm"), quantity, _meritz_shares(row, "seln_able_dqty"),
        average_price=_meritz_number(row, "avrg_unpr"), last=_meritz_number(row, "psnt_prc"),
        value=_meritz_number(row, "frcr_vltn_amt"), profit=_meritz_number(row, "vltn_prls_camt"),
        profit_rate=_meritz_number(row, "vltn_ert"), currency="USD",
    )


def _decode_meritz_us(plan: AccountPlan, root: dict) -> AccountResult:
    empty = root.get("data") is None and root.get("rsp_cd") in _MERITZ_NO_DATA
    rows = [] if empty else _rows(root, "data")
    dollars = [row for row in rows if _need_text(row, "crcd") == "USD"]
    if plan.account_method == "fetch_positions":
        return tuple(_meritz_us_position(plan, row) for row in dollars)
    if len(dollars) != 1:
        raise ValueError("crcd: DuplicateField" if dollars else "data: NoDollarRow")
    deposit = _meritz_number(dollars[0], "stnd_deps_camt")
    if deposit is None:
        raise ValueError("stnd_deps_camt: MissingField")
    return Balance(
        plan.broker, plan.environment, deposit, None, None,
        orderable_amount=_meritz_number(dollars[0], "oder_crnc_oder_able_camt"),
        withdrawable_amount=None, currency="USD",  # The publisher reports no withdrawable amount.
    )


def meritz_account_continuation(text: str) -> DailyContinuation:
    """Meritz marks a next page in the body, with code 5762 and ``tr_cont``."""
    root = parse_wire_json(text)
    if type(root) is not dict:
        return DailyContinuation.INVALID
    flag = root.get("tr_cont")
    if root.get("rsp_cd") == "5762" or flag == "1":
        return DailyContinuation.MORE
    return DailyContinuation.NONE if flag in (None, "", "0") else DailyContinuation.INVALID


def _order_id(row: dict, field: str) -> str | None:
    """Digits as received. The publisher prints zeros when there is no original order."""
    text = _text(row, field)
    if text is not None and not (len(text) <= 20 and text.isascii() and text.isdigit()):
        raise ValueError(f"{field}: InvalidNumber")
    return None if text is None or not text.strip("0") else text


def _side(label: str | None) -> Literal["buy", "sell"] | None:
    """Exact labels with at most one sign. Anything else, such as 매수취소, stays None."""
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


def _us_rows(root: dict) -> list[dict]:
    """The publisher's table says ``result_list``, two of its examples ``result_lsit``."""
    names = [name for name in ("result_list", "result_lsit") if name in root]
    if len(names) > 1:
        raise ValueError("result_list: DuplicateField")
    return _rows(root, names[0] if names else "result_list")


def _us_identity(plan: AccountPlan, row: dict) -> tuple[
    str, str, str, str | None, str, str, str | None, Literal["buy", "sell"] | None,
    str | None, str | None, str | None,
]:
    number, code, side = _order_id(row, "ord_no"), _need_text(row, "stk_cd"), _text(row, "slby_tp")
    if number is None:
        raise ValueError("ord_no: MissingField")
    sides: dict[str | None, Literal["buy", "sell"]] = {"1": "sell", "2": "buy"}
    return (plan.broker, plan.environment, number, _order_id(row, "orig_ord_no"), code, code,
            _text(row, "frgn_stk_nm"), sides.get(side), _text(row, "slby_tp_nm"),
            _text(row, "frgn_trde_nm"), _text(row, "ord_stat"))


def _decode_us(plan: AccountPlan, root: dict) -> AccountResult:
    rows = _us_rows(root)
    if plan.account_method == "fetch_balance":
        cash = [row for row in rows if _need_text(row, "crnc_code") == "USD"]
        if len(cash) != 1:
            # The paper server lists no currency at all for some accounts. Never read that as zero.
            raise ValueError("crnc_code: DuplicateField" if cash else "result_list: NoDollarRow")
        deposit = _number(cash[0], "fc_entra")
        if deposit is None:
            raise ValueError("fc_entra: MissingField")
        return Balance(
            plan.broker, plan.environment, deposit, None, None,
            orderable_amount=_number(cash[0], "fc_ord_alowa"),
            withdrawable_amount=_number(cash[0], "fc_pymn_alowa"), currency="USD",
        )
    if any(_need_text(row, "crnc_code") != "USD" for row in rows):
        raise ValueError("crnc_code: InvalidValue")
    if plan.account_method == "fetch_positions":
        return tuple(Position(
            plan.broker, plan.environment, code := _need_text(row, "stk_cd"), code,
            _text(row, "frgn_stk_nm"), _need_whole(row, "poss_qty"), _whole(row, "sell_alowq"),
            average_price=_number(row, "frgn_stk_book_uv"), last=_number(row, "now_pric"),
            value=_number(row, "evlt_amt"), profit=_number(row, "pl_amt"),
            profit_rate=_number(row, "pl_rt"), currency="USD",
        ) for row in rows)
    if plan.account_method == "fetch_open_orders":
        return tuple(OpenOrder(
            *_us_identity(plan, row), quantity=_whole(row, "ord_qty"),
            remaining=_need_whole(row, "ord_remnq"), price=_number(row, "ord_uv"),
            time=_text(row, "ord_time"), currency="USD",
        ) for row in rows)
    fills = []
    for row in rows:
        # This list also has orders without any fill.
        if (quantity := _need_whole(row, "cntr_qty")) == 0:
            continue
        price = _number(row, "cntr_uv")
        if price is None:
            raise ValueError("cntr_uv: MissingField")
        fills.append(Fill(
            *_us_identity(plan, row), price=price, quantity=quantity,
            order_quantity=_whole(row, "ord_qty"), remaining=_whole(row, "ord_remnq"),
            commission=None, tax=None, order_time=_text(row, "ord_time"), currency="USD",
        ))
    return tuple(fills)


def decode_account(plan: AccountPlan, text: str) -> AccountResult:
    """Raise ValueError with a static ``"<field>: <Kind>"`` text, never a value."""
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    if plan.broker == "meritz":
        return _decode_meritz(plan, root) if plan.venue == "KRX" else _decode_meritz_us(plan, root)
    if plan.venue != "KRX":
        return _decode_us(plan, root)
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
