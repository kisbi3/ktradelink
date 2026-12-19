"""Offline domestic-stock account projections from synthetic, parsed pages.

No account identifiers, transport, cursor following or account aggregation.
See docs/brokers/prepaper-accounts-2026-12-19.md for the source contracts.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from ktradelink.errors import (
    BrokerRejected,
    InvalidParameter,
    ResponseSchemaError,
    UnsupportedCapability,
)

__all__ = ["AccountPage", "AccountSource", "Holding", "decode_account_page"]

_BALANCE = {"paper": "VTTC8434R", "live": "TTTC8434R"}
_POWER = {"paper": "VTTC8908R", "live": "TTTC8908R"}
_SYMBOL = re.compile(r"[0-9A-Z]{6}")
_STOCK = re.compile(r"A[0-9]{6}")
# Bounded fixture syntax, not publisher size claims. No exponents or floats.
_MONEY = re.compile(r"[+-]?[0-9]{1,32}(?:\.[0-9]{1,16})?")
_SHARES = re.compile(r"\+?[0-9]{1,20}")


class _Route(Enum):
    """Each supported account projection and its recognized root fields."""

    KIS_BALANCE = ("rt_cd", "output1", "output2")
    KIS_POWER = ("rt_cd", "output")
    KIWOOM_HOLDINGS = ("return_code", "acnt_evlt_remn_indv_tot")
    KIWOOM_CASH = ("return_code", "entr", "ord_alow_amt")


_KIS_HOLDING = ("pdno", "hldg_qty", "ord_psbl_qty")
_KIWOOM_HOLDING = ("stk_cd", "rmnd_qty", "trde_able_qty")
_KIS_SUMMARY = ("dnca_tot_amt",)
_KIS_POWER = ("ord_psbl_cash", "nrcvb_buy_amt")
_ACCOUNT_FIELDS = frozenset(_KIS_HOLDING + _KIWOOM_HOLDING + _KIS_SUMMARY + _KIS_POWER).union(
    *(route.value for route in _Route)
)


@dataclass(frozen=True, slots=True)
class AccountSource:
    """Explicit fixture context. No account number, identifier or inferred exchange."""

    broker: str
    environment: str
    tr_id: str
    query_type: str
    requested_venue: str | None = None
    requested_symbol: str | None = None

    def __post_init__(self) -> None:
        self._validated_route()

    def _validated_route(self) -> _Route:
        if (any(type(v) is not str for v in (
            self.broker, self.environment, self.tr_id, self.query_type
        )) or self.environment not in _BALANCE):
            raise InvalidParameter("invalid_account_source")
        if self.broker == "kis" and self.tr_id == _BALANCE[self.environment]:
            route = _Route.KIS_BALANCE
            valid = (self.query_type in ("01", "02") and self.requested_venue is None
                     and self.requested_symbol is None)
        elif self.broker == "kis" and self.tr_id == _POWER[self.environment]:
            route = _Route.KIS_POWER
            # Only ORD_DVSN=01, no interpretation of limit-price-specific capacity.
            valid = (self.query_type == "01" and self.requested_venue is None
                     and type(self.requested_symbol) is str
                     and bool(_SYMBOL.fullmatch(self.requested_symbol)))
        elif self.broker == "kiwoom" and self.tr_id == "kt00018":
            route = _Route.KIWOOM_HOLDINGS
            valid = (self.query_type in ("1", "2") and type(self.requested_venue) is str
                     and self.requested_venue == "KRX" and self.requested_symbol is None)
        elif self.broker == "kiwoom" and self.tr_id == "kt00001":
            route = _Route.KIWOOM_CASH
            valid = (self.query_type in ("2", "3") and self.requested_venue is None
                     and self.requested_symbol is None)
        else:
            raise UnsupportedCapability("account_route_unverified")
        if not valid:
            raise InvalidParameter("invalid_account_query_context")
        return route


def _page_route(source: AccountSource) -> _Route:
    if type(source) is not AccountSource or not all(hasattr(source, k) for k in AccountSource.__slots__):
        raise InvalidParameter("invalid_account_source")
    return source._validated_route()


@dataclass(frozen=True, slots=True, repr=False)
class Holding:
    """A single reported row. Repeated symbols can represent different lots."""

    broker_symbol: str
    quantity: int
    available_quantity: int | None

    def __post_init__(self) -> None:
        if type(self.broker_symbol) is not str or not (
            _SYMBOL.fullmatch(self.broker_symbol) or _STOCK.fullmatch(self.broker_symbol)
        ):
            raise InvalidParameter("invalid_holding_symbol")
        self._validate_quantities()

    def _validate_quantities(self) -> None:
        if type(self.quantity) is not int or self.quantity < 0 or (
            self.available_quantity is not None
            and (type(self.available_quantity) is not int or self.available_quantity < 0)
        ):
            raise InvalidParameter("invalid_holding_quantity")


@dataclass(frozen=True, slots=True, repr=False)
class AccountPage:
    """One page only. Missing fields remain None. Domestic amounts use Decimal."""

    source: AccountSource
    holdings: tuple[Holding, ...] | None = None
    deposit: Decimal | None = None
    orderable_amount: Decimal | None = None
    orderable_cash: Decimal | None = None
    non_receivable_buy_amount: Decimal | None = None

    def __post_init__(self) -> None:
        route = _page_route(self.source)
        amounts = (self.deposit, self.orderable_amount, self.orderable_cash, self.non_receivable_buy_amount)
        if any(v is not None and (type(v) is not Decimal or not v.is_finite()) for v in amounts):
            raise InvalidParameter("invalid_account_amount")
        if route in (_Route.KIS_BALANCE, _Route.KIWOOM_HOLDINGS):
            codes = _STOCK if route is _Route.KIWOOM_HOLDINGS else _SYMBOL
            if type(self.holdings) is not tuple:
                raise InvalidParameter("invalid_account_holdings")
            for row in self.holdings:
                if (type(row) is not Holding or not all(hasattr(row, k) for k in Holding.__slots__)
                        or type(row.broker_symbol) is not str or not codes.fullmatch(row.broker_symbol)):
                    raise InvalidParameter("invalid_account_holdings")
                row._validate_quantities()
            valid = all(v is None for v in amounts[1:]) and (
                route is _Route.KIS_BALANCE or self.deposit is None
            )
        elif route is _Route.KIWOOM_CASH:
            valid = (self.holdings is None and any(v is not None for v in amounts[:2])
                     and all(v is None for v in amounts[2:]))
        elif route is _Route.KIS_POWER:
            valid = (self.holdings is None and all(v is None for v in amounts[:2])
                     and any(v is not None for v in amounts[2:]))
        else:
            raise UnsupportedCapability("account_route_unverified")
        if not valid:
            raise InvalidParameter("invalid_account_page_shape")


def _object(raw: object) -> dict[str, object]:
    if type(raw) is not dict or any(type(k) is not str for k in raw):
        raise ResponseSchemaError("invalid_account_object")
    return raw


def _check_fields(row: dict[str, object], allowed: tuple[str, ...]) -> None:
    # Check presence even for null or empty values. Ignore unrelated metadata.
    if not _ACCOUNT_FIELDS.intersection(row).issubset(allowed):
        raise ResponseSchemaError("ambiguous_account_fields")


def _money(row: dict[str, object], field: str) -> Decimal | None:
    if field not in row:
        return None
    value = row[field]
    if type(value) is not str or not _MONEY.fullmatch(value):
        raise ResponseSchemaError("invalid_account_amount")
    return Decimal(value)


def _shares(value: object) -> int:
    if type(value) is not str or not _SHARES.fullmatch(value):
        raise ResponseSchemaError("invalid_holding_quantity")
    return int(value)


def _holdings(raw: object, *, kis: bool) -> tuple[Holding, ...]:
    if type(raw) is not list:
        raise ResponseSchemaError("missing_account_holdings")
    fields = _KIS_HOLDING if kis else _KIWOOM_HOLDING
    code, qty, available = fields
    rows = []
    for item in raw:
        row = _object(item)
        _check_fields(row, fields)
        symbol = row.get(code)
        if type(symbol) is not str or not (_SYMBOL if kis else _STOCK).fullmatch(symbol):
            raise ResponseSchemaError("invalid_holding_symbol")
        rows.append(Holding(symbol, _shares(row.get(qty)),
                            _shares(row[available]) if available in row else None))
    return tuple(rows)


def decode_account_page(source: AccountSource, body: dict[str, object]) -> AccountPage:
    """Project a synthetic body supplied as a plain dict. No network or JSON parsing."""
    route = _page_route(source)
    root = _object(body)
    kis = source.broker == "kis"
    if ("return_code" if kis else "rt_cd") in root:
        raise ResponseSchemaError("ambiguous_account_status")
    status = root.get("rt_cd" if kis else "return_code")
    if (kis and (type(status) is not str or not status)) or (not kis and type(status) is not int):
        raise ResponseSchemaError("invalid_account_status")
    if status != ("0" if kis else 0):
        raise BrokerRejected("account_request_rejected")

    _check_fields(root, route.value)
    if route is _Route.KIS_BALANCE:
        totals = root.get("output2")
        if type(totals) is not list or len(totals) != 1:
            raise ResponseSchemaError("invalid_account_summary")
        summary = _object(totals[0])
        _check_fields(summary, _KIS_SUMMARY)
        return AccountPage(
            source, holdings=_holdings(root.get("output1"), kis=True),
            deposit=_money(summary, "dnca_tot_amt"),
        )
    if route is _Route.KIWOOM_HOLDINGS:
        return AccountPage(source, holdings=_holdings(root.get("acnt_evlt_remn_indv_tot"), kis=False))
    if route is _Route.KIWOOM_CASH:
        if "entr" not in root and "ord_alow_amt" not in root:
            raise ResponseSchemaError("missing_account_amounts")
        return AccountPage(source, deposit=_money(root, "entr"),
                           orderable_amount=_money(root, "ord_alow_amt"))
    if route is _Route.KIS_POWER:
        output = _object(root.get("output"))
        _check_fields(output, _KIS_POWER)
        if "ord_psbl_cash" not in output and "nrcvb_buy_amt" not in output:
            raise ResponseSchemaError("missing_account_amounts")
        return AccountPage(source, orderable_cash=_money(output, "ord_psbl_cash"),
                           non_receivable_buy_amount=_money(output, "nrcvb_buy_amt"))
    raise UnsupportedCapability("account_route_unverified")
