"""Trade lists at Kiwoom and Meritz (ADR 0053). Planned with the bars, decoded here."""

from ktradelink._account import _meritz_whole, _need_text, _rows, _text, _whole
from ktradelink._bars import BarPlan, _clock, _kiwoom_price, _local_clock, _meritz_price
from ktradelink._wire_json import parse_wire_json
from ktradelink.models import Trade

# How a row names the market it was executed on.
_MARKS = {
    "kiwoom": ("stex_tp", {"KRX": "KRX", "NXT": "NXT"}),
    "meritz": ("exch_code", {"1": "KRX", "2": "NXT"}),
}
_COMBINED = "통합"  # Kiwoom lists this value too. It names no market.
# Time, price, volume and cumulative volume of a row.
_FIELDS = {
    ("kiwoom", False): ("tm", "cur_prc", "cntr_trde_qty", "acc_trde_qty"),
    ("kiwoom", True): ("cntr_tm", "cur_prc", "trde_qty", None),
    ("meritz", False): ("prpr_hour", "stck_prpr", "cntg_vol", "acml_vol"),
    ("meritz", True): ("hour", "prpr", "cntg_vol", None),
}


def _executed_on(broker: str, venue: str, row: dict) -> str | None:
    """The market of a Korean trade. A row that names another market than asked is refused."""
    field, names = _MARKS[broker]
    mark, asked = _text(row, field), None if venue == "BROKER_COMPOSITE" else venue
    if mark is None or (broker == "kiwoom" and mark == _COMBINED and asked is None):
        market = asked
    else:
        market = names.get(mark)
        if market is None or asked not in (None, market):
            raise ValueError(f"{field}: VenueMismatch")
    # Meritz leaves the session blank for a KRX request. "42" is documented as NXT. The session and
    # the board are not read otherwise: KRX trades had boards that the documents do not list.
    if broker == "meritz" and venue == "KRX" and _text(row, "altn_exch_ssn_id") == "42":
        raise ValueError("altn_exch_ssn_id: VenueMismatch")
    return market


def _trade(broker: str, symbol: str, venue: str, us: bool, row: dict) -> Trade:
    clock, last, amount, total = _FIELDS[broker, us]
    kiwoom = broker == "kiwoom"
    whole = _whole if kiwoom else _meritz_whole
    price = (_kiwoom_price if kiwoom else _meritz_price)(row, last)
    if not price:
        raise ValueError(f"{last}: ZeroPrice")
    volume = whole(row, amount)
    if volume is None:
        raise ValueError(f"{amount}: MissingField")
    sign = None
    if kiwoom:  # The sign is a mark, not a part of the volume.
        first = _need_text(row, amount)[0]
        sign, volume = first if first in "+-" else None, abs(volume)
    cumulative = None if total is None else whole(row, total)
    for name, count in ((amount, volume), (total, cumulative)):
        if count is not None and count < 0:
            raise ValueError(f"{name}: NegativeVolume")
    return Trade(
        symbol, venue, broker, price, volume,
        _local_clock(row) if us and not kiwoom else _clock(row, clock),
        cumulative, None if us else _executed_on(broker, venue, row), sign)


def decode_trades(broker: str, symbol: str, venue: str, root: dict, *, us: bool,
                  limit: int | None = None) -> tuple[Trade, ...]:
    """The trades of one page, oldest first. One invalid row refuses the page."""
    if broker == "kiwoom":
        rows = _rows(root, "result_list" if us else "tdy_pred_cntr")
    else:
        rows = _rows(root, "data")
        if not rows and venue != "NXT":
            # A wrong exchange or symbol gets a success code and no rows. So does a share that is
            # not on NXT, which is no error.
            raise ValueError("data: NoTrades")
    trades = [_trade(broker, symbol, venue, us, row) for row in reversed(rows)]
    return tuple(trades if limit is None else trades[-limit:])


def decode_krx_trades(plan: BarPlan, text: str) -> tuple[Trade, ...]:
    root = parse_wire_json(text)
    if type(root) is not dict:
        raise ValueError("root: InvalidEnvelope")
    # The specification lists no code here. If one comes, it must be the one that was sent.
    if plan.broker == "kiwoom" and root.get("stk_cd") not in (None, "", plan.sent_symbol):
        raise ValueError("stk_cd: SymbolMismatch")
    return decode_trades(plan.broker, plan.symbol, plan.venue, root, us=False, limit=plan.limit)
