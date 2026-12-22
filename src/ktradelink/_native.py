"""Private optional Rust seam, NOT a published brokerage client."""

from importlib import import_module
from types import ModuleType

from ktradelink.models import Candle, OrderBook, Ticker

_MODULE = "_ktradelink_native"
_CONTRACT_VERSION = 7  # Kiwoom quote price magnitudes and ticker zeros (ADR 0031).
_KIWOOM_SATURATED = 4_294_967_295


class NativeCoreUnavailable(ImportError):
    """The optional native module is absent or has an incompatible contract."""


def _load_native() -> ModuleType:
    try:
        module = import_module(_MODULE)
    except ModuleNotFoundError as exc:
        if exc.name != _MODULE:
            raise  # A broken transitive dependency is not an absent extension.
        raise NativeCoreUnavailable(
            "Optional Rust core is not installed. Build bindings/python first; "
            "ordinary ktradelink.models remain available."
        ) from exc
    contract = getattr(module, "CONTRACT_VERSION", None)
    if type(contract) is not int or contract != _CONTRACT_VERSION:
        raise NativeCoreUnavailable("Incompatible native core contract; rebuild bindings/python.")
    return module


def core_version() -> str:
    value = getattr(_load_native(), "CORE_VERSION", None)
    if not isinstance(value, str) or not value:
        raise NativeCoreUnavailable("Native CORE_VERSION must be a nonempty string.")
    return value


def _check_kiwoom_volume(volume: int | None) -> None:
    # Offline callers bypass the public preflight. Refuse an older contract-7
    # extension that returned the sentinel as actual volume (ADR 0033).
    if volume == _KIWOOM_SATURATED:
        raise NativeCoreUnavailable("Incompatible Kiwoom volume decoder; rebuild bindings/python.")


def build_ticker(
    symbol: str, venue: str, broker: str, *, last: str | None = None,
    open: str | None = None, high: str | None = None, low: str | None = None,
    previous_close: str | None = None, bid: str | None = None, ask: str | None = None,
    volume: int | None = None, timestamp: int | None = None,
    retrieved_at: int | None = None, scope_description: str | None = None,
) -> Ticker:
    """Internal normalized-text construction probe, NOT fetch_ticker.

    No native fallback, network I/O, broker parsing or hidden metadata forwarding.
    Public users continue to consume the existing Ticker class.
    """
    result = _load_native()._build_ticker(
        symbol, venue, broker, last=last, open=open, high=high, low=low,
        previous_close=previous_close, bid=bid, ask=ask, volume=volume,
        timestamp=timestamp, retrieved_at=retrieved_at, scope_description=scope_description,
    )
    if not isinstance(result, Ticker):
        raise RuntimeError("Native core returned an incompatible model type.")
    return result


def decode_ticker_candidate(broker: str, symbol: str, venue: str, payload: str) -> Ticker:
    """PRIVATE offline publisher-evidence decoder; NO broker/network request.

    The caller's KRX/symbol context is not proof of an exchange-sourced price.
    Supports six restricted synthetic response shapes, with strict validation.
    Never expose this as a production/public fetch_ticker implementation.
    """
    result = _load_native()._decode_ticker_candidate(broker, symbol, venue, payload)
    if not isinstance(result, Ticker):
        raise RuntimeError("Native decoder returned an incompatible model type.")
    if broker == "kiwoom":
        _check_kiwoom_volume(result.volume)
    return result


def decode_order_book_candidate(
    broker: str, symbol: str, venue: str, payload: str, *, limit: int | None = None
) -> OrderBook:
    """PRIVATE offline order-book (호가) decoder; NO broker/network request.

    KRX caller context for KIS, Kiwoom, LS, DB and Meritz. Toss accepts
    BROKER_COMPOSITE only. The per-side cap is 1..5 for DB and 1..10
    otherwise. Public calls also require the client gates.
    """
    result = _load_native()._decode_order_book_candidate(
        broker, symbol, venue, payload, limit=limit
    )
    if not isinstance(result, OrderBook):
        raise RuntimeError("Native decoder returned an incompatible model type.")
    return result


def decode_kiwoom_regular_daily_candidate(
    symbol: str, venue: str, adjustment: str, payload: str,
) -> tuple[Candle, ...]:
    """Decode only a ka11081 body. Never fall back to the ka10081 decoder."""
    result = _load_native()._decode_kiwoom_regular_daily_candidate(
        symbol, venue, adjustment, payload
    )
    if type(result) is not tuple or not all(type(item) is Candle for item in result):
        raise RuntimeError("Native decoder returned an incompatible model type.")
    for bar in result:
        _check_kiwoom_volume(bar.volume)
    return result


def decode_daily_candles_candidate(
    broker: str, symbol: str, venue: str, adjustment: str, payload: str,
) -> tuple[Candle, ...]:
    """PRIVATE offline daily (1d) candle decoder; NO broker/network request.

    Supports Kiwoom ka10081, LS t8451 and DB CHARTDAY synthetic payloads for
    KRX caller context. Never expose this as a published fetch_ohlcv.
    """
    result = _load_native()._decode_daily_candles_candidate(
        broker, symbol, venue, adjustment, payload
    )
    if type(result) is not tuple or not all(isinstance(item, Candle) for item in result):
        raise RuntimeError("Native decoder returned an incompatible model type.")
    if broker == "kiwoom":
        for bar in result:
            _check_kiwoom_volume(bar.volume)
    return result
