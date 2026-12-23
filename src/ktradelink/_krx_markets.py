"""The two Korean markets, and both combined, as each broker names them (ADR 0052 to 0054)."""

from collections.abc import Callable
from dataclasses import replace
from typing import Final, TypeVar

from ktradelink.models import OrderBook, Ticker

COMPOSITE_SCOPE: Final = "KRX and NXT combined by the broker"
_Quote = TypeVar("_Quote", Ticker, OrderBook)

# A suffix of the code at Kiwoom, a parameter at Meritz.
KRX_MARKETS = {
    "KRX": {"kiwoom": "", "meritz": "J"},
    "NXT": {"kiwoom": "_NX", "meritz": "NJ"},
    "BROKER_COMPOSITE": {"kiwoom": "_AL", "meritz": "TJ"},
}


def sent_code(broker: str, code: str, venue: str) -> str:
    """The code as the broker receives it. Kiwoom repeats it in its answer."""
    return code + KRX_MARKETS[venue]["kiwoom"] if broker == "kiwoom" else code


def takes_market(broker: str, venue: object) -> bool:
    return type(venue) is str and venue in KRX_MARKETS and broker in KRX_MARKETS[venue]


def decode_market_quote(
    decode: Callable[[str, str, str, str], _Quote], broker: str, symbol: str, venue: str, text: str,
) -> _Quote:
    """Read a Kiwoom or Meritz quote of any Korean market with the native decoder.

    The answer has the same fields in every market, and the native decoder takes
    KRX only. It checks the code as sent. The market asked for is named here.
    """
    if venue == "KRX" or not takes_market(broker, venue):
        return decode(broker, symbol, venue, text)
    quote = decode(broker, sent_code(broker, symbol, venue), "KRX", text)
    return replace(quote, symbol=symbol, venue=venue,
                   scope_description=COMPOSITE_SCOPE if venue == "BROKER_COMPOSITE" else None)
