"""Paper order values as the broker reported them. Nothing is derived or summed."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal


@dataclass(frozen=True, slots=True)
class OrderReceipt:
    """The broker accepted one instruction. This is not a fill.

    ``order_id`` belongs to this instruction: an amendment or cancellation
    gets its own number. ``original_order_id`` is the number the broker
    reported for the order it changed, or ``None``. ``venue`` is the exchange
    that the instruction named.
    """

    broker: str
    environment: str
    action: Literal["buy", "sell", "amend", "cancel"]
    symbol: str
    order_id: str
    original_order_id: str | None = None
    venue: str = "KRX"


@dataclass(frozen=True, slots=True, repr=False)
class OpenOrder:
    """One reported row of an order that is not completely filled.

    ``side`` is set only for the buy and sell labels, amended or not. ``side_label``,
    ``type_label`` and ``status`` keep the broker's text. ``time`` is HHmmss
    in Korean time as received. A US row has ``currency="USD"``, its own code
    as ``symbol`` and ``time`` as HH:mm:ss, whose time zone is not published.
    Meritz sends codes, shown here as the names the publisher gives for them.
    ``date`` (YYYYMMDD as received) and ``venue`` (the listing exchange, ``None`` if
    the code is not a known one) are reported only for US orders at Meritz.
    The default ``repr`` hides every field.
    """

    broker: str
    environment: str
    order_id: str
    original_order_id: str | None
    broker_symbol: str
    symbol: str | None
    name: str | None
    side: Literal["buy", "sell"] | None
    side_label: str | None
    type_label: str | None
    status: str | None
    quantity: int | None
    remaining: int
    price: Decimal | None
    time: str | None
    currency: str = "KRW"
    date: str | None = None
    venue: str | None = None


@dataclass(frozen=True, slots=True, repr=False)
class Fill:
    """One reported fill row.

    The publisher does not say whether a row is one execution or the total of
    an order, so add rows up only after checking that. ``order_time`` is the
    time of the order, not of the fill. US rows differ as in ``OpenOrder``.
    A Meritz row is one order with the total filled so far.
    The default ``repr`` hides every field.
    """

    broker: str
    environment: str
    order_id: str
    original_order_id: str | None
    broker_symbol: str
    symbol: str | None
    name: str | None
    side: Literal["buy", "sell"] | None
    side_label: str | None
    type_label: str | None
    status: str | None
    price: Decimal
    quantity: int
    order_quantity: int | None
    remaining: int | None
    commission: Decimal | None
    tax: Decimal | None
    order_time: str | None
    currency: str = "KRW"
