"""Offline domestic cash-equity intentions and externally observed order states.

No account, order sender, broker payload, local fill model or retry mechanism.
A local reference cannot prove broker identity or deduplicate a submission.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Literal
from uuid import UUID

from ktradelink._public_client import ENVIRONMENTS, KNOWN_BROKERS, _check_symbol
from ktradelink.errors import InvalidParameter, InvalidVenue

__all__ = [
    "OrderIntent", "OrderRef", "OrderReport", "OrderStatus",
    "kis_daily_report", "kiwoom_unfilled_report",
]


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderRef:
    """Caller-assigned opaque correlation key, scoped to one order or instruction."""

    broker: str
    environment: Literal["paper", "live"]
    venue: Literal["KRX", "NXT"]
    symbol: str
    local_id: UUID = field(repr=False)

    def __post_init__(self) -> None:
        self._validate()

    def _validate(self) -> None:
        if type(self.broker) is not str or self.broker not in KNOWN_BROKERS:
            raise InvalidParameter("unknown_broker")
        if type(self.environment) is not str or self.environment not in ENVIRONMENTS:
            raise InvalidParameter("unknown_environment")
        if type(self.venue) is not str or self.venue not in ("KRX", "NXT"):
            raise InvalidVenue("order_requires_single_venue")
        if self.environment == "paper" and self.venue == "NXT":
            raise InvalidVenue("paper_order_requires_krx")
        _check_symbol(self.symbol, self.broker)
        # A UUID instance alone does not guarantee a usable integer payload.
        if (type(self.local_id) is not UUID or type(getattr(self.local_id, "int", None)) is not int
                or not 0 < self.local_id.int < (1 << 128)):
            raise InvalidParameter("invalid_local_order_reference")


def _checked_ref(value: object, error: str, *, broker: str | None = None) -> OrderRef:
    """Validate even restored references before comparing fields or looking up a venue."""
    if type(value) is not OrderRef or not all(hasattr(value, key) for key in OrderRef.__slots__):
        raise InvalidParameter(error)
    value._validate()
    if broker is not None and value.broker != broker:
        raise InvalidParameter(error)
    return value


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderIntent:
    """Human intention only. A quantity always specifies an explicit share count.

    Amend and cancel use their own reference and name the targeted order.
    Quantity means the shares affected, never an implicit all-remaining flag.
    """

    ref: OrderRef
    action: Literal["buy", "sell", "amend", "cancel"]
    quantity: int
    order_type: Literal["limit", "market"] | None = None
    limit_price: Decimal | None = None
    target: OrderRef | None = None

    def __post_init__(self) -> None:
        ref = _checked_ref(self.ref, "invalid_order_reference")
        if type(self.action) is not str or self.action not in ("buy", "sell", "amend", "cancel"):
            raise InvalidParameter("invalid_order_action")
        if type(self.quantity) is not int or self.quantity <= 0:
            raise InvalidParameter("explicit_share_count_required")
        if self.action in ("amend", "cancel"):
            target = _checked_ref(self.target, "invalid_order_target")
            if (target.local_id == ref.local_id
                    or target.broker != ref.broker or target.environment != ref.environment
                    or target.symbol != ref.symbol or target.venue != ref.venue):
                raise InvalidParameter("invalid_order_target")
        elif self.target is not None:
            raise InvalidParameter("new_order_cannot_target_prior_order")

        kind = self.order_type
        if self.action == "cancel":
            if kind is not None:
                raise InvalidParameter("cancel_has_no_order_type")
        elif type(kind) is not str or kind not in ("limit", "market"):
            raise InvalidParameter("explicit_order_type_required")
        price = self.limit_price
        if kind == "limit":
            if (type(price) is not Decimal or not price.is_finite()
                    or price.is_signed() or price.is_zero()):
                raise InvalidParameter("positive_decimal_limit_required")
        elif price is not None:
            raise InvalidParameter("unexpected_order_price")


class OrderStatus(StrEnum):
    """Normalized external observation, independent of transport delivery."""

    UNKNOWN = "unknown"
    RECEIVED = "received"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    AMENDED = "amended"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderReport:
    """One externally reported snapshot. Never infer missing quantities or finality.

    A cancellation may retain earlier fills. Missing quantity, zero and
    unconfirmed status remain distinct. No snapshot authorizes a retry.
    """

    ref: OrderRef
    status: OrderStatus
    ordered: int | None = None
    cumulative_filled: int | None = None
    remaining: int | None = None

    def __post_init__(self) -> None:
        _checked_ref(self.ref, "invalid_order_report")
        if type(self.status) is not OrderStatus:
            raise InvalidParameter("invalid_order_report")
        total, filled, left = self.ordered, self.cumulative_filled, self.remaining
        for value in (total, filled, left):
            if value is not None and (type(value) is not int or value < 0):
                raise InvalidParameter("invalid_reported_share_count")
        if total is not None and (
            (filled is not None and filled > total)
            or (left is not None and left > total)
            or (filled is not None and left is not None and filled + left > total)
        ):
            raise InvalidParameter("reported_shares_exceed_order")
        if self.status is OrderStatus.PARTIALLY_FILLED and (
            filled == 0 or total in (0, 1)
            or (total is not None and (filled == total or left == total))
        ):
            raise InvalidParameter("contradictory_partial_fill")
        if self.status is OrderStatus.FILLED and (
            total == 0 or filled == 0 or left not in (None, 0)
            or (total is not None and filled is not None and total != filled)
        ):
            raise InvalidParameter("contradictory_full_fill")
        if self.status is OrderStatus.REJECTED and filled not in (None, 0):
            raise InvalidParameter("contradictory_rejection")


def _shares(text: str | None) -> int | None:
    # A bounded offline subset. No trimming, coercion, signed values or floats.
    if text is None:
        return None
    if type(text) is not str or not (1 <= len(text) <= 20 and text.isascii() and text.isdigit()):
        raise InvalidParameter("invalid_report_quantity_text")
    return int(text)


def kis_daily_report(
    *, ref: OrderRef, rt_cd: str, pdno: str, ord_qty: str | None,
    tot_ccld_qty: str | None, rmn_qty: str | None,
) -> OrderReport:
    """Project selected fields of one pre-correlated KIS daily output1 row.

    Caller must verify order identity, scope and venue independently. A
    successful query and even a zero remainder do not establish order status.
    """
    _checked_ref(ref, "wrong_order_report_broker", broker="kis")
    if type(rt_cd) is not str or rt_cd != "0":
        raise InvalidParameter("order_query_success_unconfirmed")
    if type(pdno) is not str or pdno != ref.symbol:
        raise InvalidParameter("order_report_symbol_mismatch")
    return OrderReport(
        ref=ref, status=OrderStatus.UNKNOWN, ordered=_shares(ord_qty),
        cumulative_filled=_shares(tot_ccld_qty), remaining=_shares(rmn_qty),
    )


def kiwoom_unfilled_report(
    *, ref: OrderRef, return_code: int, stk_cd: str, stex_tp: str,
    ord_stt: str | None, ord_qty: str | None, oso_qty: str | None,
) -> OrderReport:
    """Project fields of one pre-correlated Kiwoom ka10075 oso row.

    Only the documented receipt label is mapped. Never subtract the
    unfilled quantity from the original or treat cntr_qty as cumulative.
    """
    _checked_ref(ref, "wrong_order_report_broker", broker="kiwoom")
    if type(return_code) is not int or return_code != 0:
        raise InvalidParameter("order_query_success_unconfirmed")
    if type(stk_cd) is not str or stk_cd != ref.symbol:
        raise InvalidParameter("order_report_symbol_mismatch")
    if type(stex_tp) is not str or stex_tp != {"KRX": "1", "NXT": "2"}[ref.venue]:
        raise InvalidParameter("order_report_venue_mismatch")
    if ord_stt is not None and type(ord_stt) is not str:
        raise InvalidParameter("invalid_order_status_text")
    status = OrderStatus.RECEIVED if ord_stt == "접수" else OrderStatus.UNKNOWN
    return OrderReport(ref=ref, status=status, ordered=_shares(ord_qty), remaining=_shares(oso_qty))
