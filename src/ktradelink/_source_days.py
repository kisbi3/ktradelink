"""Offline source observations. No request planner, transport or regular-session claim."""

from dataclasses import dataclass
from decimal import Decimal

from ktradelink._native import _load_native


@dataclass(frozen=True, slots=True)
class SourceDay:
    """One daily row, retaining the caller's literal publisher adjustment selector."""

    broker: str
    symbol: str
    venue: str
    selector: str
    date: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int

    @property
    def scope_description(self) -> str:
        return {
            "kis": "KIS FHKST03010100 D J, session and adjustment meaning unverified",
            "toss": "Toss domestic 1d KRX + NXT, KRX only where NXT is unavailable",
            "meritz": "Meritz ohhts_1002_003r J, includes after-market trades",
        }[self.broker]


def decode_source_days(
    broker: str, symbol: str, *, venue: str, selector: str, http_status: int, payload: str,
) -> tuple[SourceDay, ...]:
    """Validate a single caller-supplied page, never a complete history.

    KIS FID_ORG_ADJ_PRC and Meritz mod_stpr_cls_code accept "0" or "1".
    Toss adjusted accepts "true" or "false". No guessing missing values.
    """
    if type(http_status) is not int or http_status != 200:
        raise ValueError("unsuccessful daily HTTP response")
    if any(type(x) is not str for x in (broker, symbol, venue, selector, payload)):
        raise ValueError("invalid daily arguments")
    rows = _load_native()._decode_source_days(broker, symbol, venue, selector, payload)
    if type(rows) is not tuple or any(
        type(row) is not SourceDay or (row.broker, row.symbol, row.venue, row.selector)
        != (broker, symbol, venue, selector) for row in rows
    ):
        raise ValueError("incompatible daily source result")
    return rows
