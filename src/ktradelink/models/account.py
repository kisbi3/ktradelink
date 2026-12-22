"""Account values as the broker reported them. No totals or estimates are added."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True, repr=False)
class Balance:
    """Cash of one account in ``currency``. A value the broker left out is ``None``.

    The default ``repr`` hides every amount, so logging the object by
    accident does not record them.
    """

    broker: str
    environment: str
    deposit: Decimal
    deposit_d1: Decimal | None
    deposit_d2: Decimal | None
    orderable_amount: Decimal | None
    withdrawable_amount: Decimal | None
    currency: str = "KRW"


@dataclass(frozen=True, slots=True, repr=False)
class Position:
    """One reported holding row. The same symbol can appear in several rows.

    ``broker_symbol`` is the code as received. ``symbol`` is its six-character
    code without the market prefix, or ``None`` for an unknown format. For a US
    row, Kiwoom gives its own code, such as ``BRKb``, in both, and Meritz ``AAPL.OQ``
    and ``AAPL``. Prices are in ``currency``. ``quantity`` is an ``int``, except for
    a fractional US holding at Meritz, which is an exact ``Decimal``.
    ``profit_rate`` is in percent. The default ``repr`` hides every field.
    """

    broker: str
    environment: str
    broker_symbol: str
    symbol: str | None
    name: str | None
    quantity: int | Decimal
    sellable_quantity: int | Decimal | None
    average_price: Decimal | None
    last: Decimal | None
    value: Decimal | None
    profit: Decimal | None
    profit_rate: Decimal | None
    currency: str = "KRW"
