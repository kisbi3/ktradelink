"""Kiwoom account reads (ADR 0034, 0041), order lookups (ADR 0035), Meritz live
account reads (ADR 0038, 0046), its order lookups (ADR 0047) and US reads of a
Kiwoom paper account (ADR 0045).

The token selects the account. No account number is sent, read or returned,
although each ka10075 row contains one.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal

from ktradelink._daily_history import DailyContinuation
from ktradelink._order import MAX_AMOUNT, MERITZ_VENDORS, is_order_day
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
    "fetch_open_orders": ("/trading/v1/overseas/orders/today",
                          (("cntg_cls_code", "2"), ("seln_byov_clcd", "0"))),
    "fetch_fills": ("/trading/v1/overseas/orders/today",
                    (("cntg_cls_code", "1"), ("seln_byov_clcd", "0"))),
}
_MERITZ_HISTORY = {"fetch_open_orders": "2", "fetch_fills": "1"}  # shares left, shares filled
# Names that the publisher gives for its codes. An unlisted code is shown as received.
_MERITZ_SIDES: dict[str | None, Literal["buy", "sell"]] = {"1": "sell", "2": "buy"}
_MERITZ_SIDE_NAMES = {"1": "매도", "2": "매수"}
_MERITZ_CHANGES = {"KRX": {"1": "", "2": "정정", "3": "취소"}, "US": {"0": "", "1": "정정", "2": "취소"}}
_MERITZ_TYPES = {
    "KRX": {"01": "지정가", "05": "시장가", "06": "조건부지정가", "12": "최유리지정가", "13": "최우선지정가",
            "61": "장전시간외", "71": "장후시간외", "81": "시간외단일가"},
    "US": {"1": "시장가", "2": "지정가", "4": "LOO", "5": "LOC", "6": "MOO", "7": "MOC",
           "8": "Limit VWAP", "9": "Limit TWAP", "A": "VWAP", "B": "TWAP"},
}
_MERITZ_STATES = {
    "KRX": {"0": "미접수", "1": "접수", "2": "확인", "3": "거부"},
    "US": {"0": "정상", "1": "거부", "2": "자동거부", "3": "자동취소(체결후)", "4": "미접수"},
}
_MERITZ_VENUES = {code: venue for venue, code in MERITZ_VENDORS.items()}
# ovrs_stck_exch_idno of the publisher's exchange list. Its examples use OQ as the suffix of a code.
_MERITZ_SUFFIXES = {"OQ": "NASDAQ", "NY": "NYSE", "AX": "AMEX"}
_SUFFIX = re.compile("[A-Z]{1,2}")
# What an ordinary open US limit order says. Every field is documented as required.
_ORDINARY = {
    "ovrs_stck_mrkt_tr_cls_code": ("01",),  # US
    "seln_byov_clcd": ("1", "2"),  # sell, buy
    "aspr_type_code": ("2",),  # limit
    "oder_rctf_cncl_cls_code": ("0", "1"),  # new, amended; not a cancellation
    "rctf_cncl_cls_code": ("1", "2"),  # normal, amended; not cancelled
    "ovrs_stck_oder_stat_cls_code": ("0", "4"),  # normal, not yet accepted
    "loan_dtl_type_code": ("0000",),
}
_ORDINARY_BLANK = ("ovrs_stck_rfus_idnt_code", "ovrs_stck_rfus_reas", "loan_date")
_DAY = re.compile("[0-9]{8}")
_MERITZ_NO_DATA = ("5820", "5822")
_ONE_SYMBOL = {"fetch_open_orders": "all_stk_tp", "fetch_fills": "qry_tp"}
_SIDES: dict[str | None, Literal["buy", "sell"]] = {
    "매수": "buy", "매도": "sell", "매수정정": "buy", "매도정정": "sell",
}
AccountResult = Balance | tuple[Position, ...] | tuple[OpenOrder, ...] | tuple[Fill, ...] | tuple[int, str]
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
    day: str | None = None  # Only the Meritz KRX order list asks for one day, as YYYYMMDD.
    # Order number, symbol and venue: read the list only to find this one order to change.
    target: tuple[str, str, str] | None = field(default=None, repr=False)


def _meritz_history(environment: str, account_method: str, symbol: str | None,
                    day: str | None) -> AccountPlan:
    try:
        if type(day) is not str or not _DAY.fullmatch(day):
            raise ValueError
        datetime.strptime(day, "%Y%m%d")
    except ValueError:
        raise QuotePlanUnavailable("order list needs one day") from None
    query: tuple[tuple[str, str], ...] = (
        ("oder_date", day), ("deal_cls_code", "0"),
        ("cntg_cls_code", _MERITZ_HISTORY[account_method]), ("sort_stnd_code", "2"))
    if symbol is not None:
        query += (("iscd", _checked_symbol("meritz", symbol)),)
    return AccountPlan("meritz", environment, account_method, symbol, _origin("meritz", environment),
                       (), None, "GET", "/trading/v1/orders/history", query, day=day)


def plan_account(broker: str, environment: str, account_method: str,
                 symbol: str | None = None, *, venue: str = "KRX", day: str | None = None,
                 target: tuple[str, str, str] | None = None) -> AccountPlan:
    if target is not None and (broker, environment, account_method, venue) != (
            "meritz", "live", "fetch_open_orders", "US"):
        raise QuotePlanUnavailable("account read takes no order")
    if (broker, environment, venue) == ("meritz", "live", "KRX") and account_method in (
            "fetch_open_orders", "fetch_fills"):
        return _meritz_history(environment, account_method, symbol, day)
    if day is not None:
        raise QuotePlanUnavailable("account read takes no day")
    if (broker, environment, venue) == ("meritz", "live", "US"):
        if type(account_method) is not str or account_method not in _MERITZ_US_REQUESTS:
            raise QuotePlanUnavailable("account route not enabled")
        if symbol is not None:
            raise QuotePlanUnavailable("account read takes no symbol")
        path, query = _MERITZ_US_REQUESTS[account_method]
        return AccountPlan(broker, environment, account_method, None,
                           _origin(broker, environment), (), None, "GET", path, query, venue,
                           target=target)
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


def kiwoom_chart_rows(root: dict, field: str, venue: str, expected: tuple[str, ...]) -> list[dict]:
    """The rows of a Korean chart page.

    For a share that is not on NXT, Kiwoom sends one row with every field blank. Only that
    row, with all ``expected`` fields, means that there is none.
    """
    rows = _rows(root, field)
    if (venue == "NXT" and len(rows) == 1 and all(name in rows[0] for name in expected)
            and all(value == "" for value in rows[0].values())):
        return []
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


def _meritz_order_id(row: dict, field: str) -> str | None:
    """A JSON integer of at most eleven digits. Zero means that there is none."""
    number = _meritz_whole(row, field)
    if number is not None and not 0 <= number < 10**11:
        raise ValueError(f"{field}: InvalidNumber")
    return str(number) if number else None


def _meritz_identity(plan: AccountPlan, row: dict) -> tuple[
    str, str, str, str | None, str, str | None, str | None, Literal["buy", "sell"] | None,
    str | None, str | None, str | None,
]:
    domestic = plan.venue == "KRX"
    name, side, change, kind, state = (
        ("kor_issu_abwr_name", "deal_cls_code", "rctf_cncl_cls_code", "oder_cls_code",
         "oder_pros_stat_cls_code") if domestic else
        ("iscd_name", "seln_byov_clcd", "oder_rctf_cncl_cls_code", "aspr_type_code",
         "ovrs_stck_oder_stat_cls_code"))
    number, code = _meritz_order_id(row, "oder_no"), _need_text(row, "iscd")
    if number is None:
        raise ValueError("oder_no: MissingField")
    if domestic:
        match = _CODE.fullmatch(code)
        symbol = match[1] if match else None
        if plan.symbol not in (None, symbol):
            raise ValueError("iscd: SymbolMismatch")
    else:
        symbol = _text(row, "ovrs_stck_symb_iscd")
    sold, changed = _text(row, side), _text(row, change)
    label = None if sold is None else (
        _MERITZ_SIDE_NAMES.get(sold, sold) + _MERITZ_CHANGES[plan.venue].get(changed or "", changed or ""))
    sort, status = _text(row, kind), _text(row, state)
    return (plan.broker, plan.environment, number, _meritz_order_id(row, "orgl_oder_no"), code,
            symbol, _text(row, name), _MERITZ_SIDES.get(sold), label,
            None if sort is None else _MERITZ_TYPES[plan.venue].get(sort, sort),
            None if status is None else _MERITZ_STATES[plan.venue].get(status, status))


def _names_listing(code: str, symbol: str, venue: str) -> bool:
    """Whether ``PLTR.OQ`` is ``PLTR`` on ``venue``. ``BRK.B`` may also be ``BRKb.NY``."""
    base, _, suffix = code.rpartition(".")
    stem, share, letter = symbol.rpartition(".")
    names = (symbol, stem + letter.lower()) if share and len(letter) == 1 else (symbol,)
    if base not in names or not _SUFFIX.fullmatch(suffix):
        return False
    # Only NASDAQ has published examples, so another spelling elsewhere is no conflict.
    return _MERITZ_SUFFIXES.get(suffix, venue) == venue and (suffix == "OQ") == (venue == "NASDAQ")


def _us_order_to_change(target: tuple[str, str, str], root: dict) -> tuple[int, str] | tuple[()]:
    """Shares left and date of the listed order that a US change may name, or nothing.

    The change itself carries neither symbol nor exchange. So the raw row has to show
    an ordinary open limit order of the caller's instrument, with counts that agree.
    ``target`` is order number, symbol, and an exchange or ``"US"``.
    """
    if root.get("rsp_cd") != "5766":  # Only a completed lookup, not "no data" with a row.
        return ()
    order_id, symbol, wanted = target
    matches = []
    for row in _rows(root, "data"):
        # Every market counts: the change names only the date and the number. A row
        # without a number leaves open whether the number is unique.
        number = _meritz_order_id(row, "oder_no")
        if number is None:
            raise ValueError("oder_no: MissingField")
        if number == order_id:
            matches.append(row)
    if len(matches) != 1:
        return ()
    row = matches[0]
    venue = _MERITZ_VENUES.get(_text(row, "ovrs_exch_vndr_idno") or "")
    if (venue is None or wanted not in ("US", venue)
            or _text(row, "ovrs_stck_symb_iscd") != symbol
            or not _names_listing(_need_text(row, "iscd"), symbol, venue)
            or any(_text(row, field) not in values for field, values in _ORDINARY.items())
            or any((_text(row, field) or "").strip() for field in _ORDINARY_BLANK)
            or _meritz_whole(row, "loan_srno") != 0  # Explicit: a missing number proves nothing.
            or _text(row, "deal_cls_code") != _text(row, "seln_byov_clcd")):
        return ()
    # A new order says zero for its original. An amended one names another order.
    original = _meritz_order_id(row, "orgl_oder_no")
    if _text(row, "oder_rctf_cncl_cls_code") == "0":
        if _meritz_whole(row, "orgl_oder_no") != 0:
            return ()
    elif original is None or original == order_id:
        return ()
    price, day = _meritz_number(row, "ovrs_stck_oder_prc"), _text(row, "oder_date")
    ordered, filled, cancelled, left, changeable = (_meritz_whole(row, field) for field in (
        "odqt", "cntg_qty", "cncl_cnfr_qty", "ncnt_qty", "oder_able_qty"))
    if (price is None or price <= 0 or day is None or not is_order_day(day)
            or ordered is None or filled is None or cancelled is None or left is None
            or filled < 0 or cancelled < 0 or not 0 < left <= MAX_AMOUNT
            or filled + cancelled + left > ordered or changeable != left
            or filled and _text(row, "ovrs_stck_oder_stat_cls_code") == "4"):  # not yet accepted
        return ()
    # Fill price and amount are zero without a fill, and only then.
    for name in ("cntg_crnc_prc", "cntg_camt"):
        value = _meritz_number(row, name)
        if value is None or value < 0 or (value > 0) != (filled > 0):
            return ()
    return left, day


def _meritz_orders(plan: AccountPlan, root: dict) -> tuple[OpenOrder, ...] | tuple[Fill, ...]:
    if root.get("data") is None and root.get("rsp_cd") in _MERITZ_NO_DATA:
        return ()
    rows, domestic = _rows(root, "data"), plan.venue == "KRX"
    if not domestic:
        rows = [row for row in rows if _need_text(row, "ovrs_stck_mrkt_tr_cls_code") == "01"]
    currency = "KRW" if domestic else "USD"
    asked, filled, paid = (("oder_unpr", "total_cntg_qty", "cntg_unpr") if domestic
                           else ("ovrs_stck_oder_prc", "cntg_qty", "cntg_crnc_prc"))
    orders, fills = [], []
    for row in rows:
        time = _text(row, "oder_pros_sta_time" if domestic else "oder_exec_ymdh")
        if time is not None:  # HHMMSS and more digits, or "YYYY-MM-DD HH:MM:SS".
            time = time[:6] if domestic else time[11:] or time
        left = _meritz_whole(row, "ncnt_qty")
        if plan.account_method == "fetch_open_orders":
            if left is None:
                raise ValueError("ncnt_qty: MissingField")
            orders.append(OpenOrder(
                *_meritz_identity(plan, row), quantity=_meritz_whole(row, "odqt"), remaining=left,
                price=_meritz_number(row, asked), time=time, currency=currency,
                date=None if domestic else _text(row, "oder_date"),
                venue=None if domestic else _MERITZ_VENUES.get(
                    _text(row, "ovrs_exch_vndr_idno") or "")))
            continue
        quantity, price = _meritz_whole(row, filled), _meritz_number(row, paid)
        if quantity is None or price is None:
            raise ValueError(f"{filled if quantity is None else paid}: MissingField")
        fills.append(Fill(
            *_meritz_identity(plan, row), price=price, quantity=quantity,
            order_quantity=_meritz_whole(row, "odqt"), remaining=left,
            commission=None if domestic else _meritz_number(row, "oder_cfee"), tax=None,
            order_time=time, currency=currency))
    return tuple(orders) if plan.account_method == "fetch_open_orders" else tuple(fills)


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
        if plan.target is not None:
            return _us_order_to_change(plan.target, root)
        if plan.account_method in ("fetch_open_orders", "fetch_fills"):
            return _meritz_orders(plan, root)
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
