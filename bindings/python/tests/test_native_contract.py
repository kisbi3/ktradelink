"""Real extension tests. A missing native module MUST fail, never silently skip."""

from dataclasses import FrozenInstanceError, fields
from decimal import Decimal, localcontext
from importlib import import_module

import pytest

from ktradelink._native import build_ticker, core_version
from ktradelink.models import Ticker

native = import_module("_ktradelink_native")
PRICE_FIELDS = ("last", "open", "high", "low", "previous_close", "bid", "ask")


def quote(**kwargs) -> Ticker:
    return build_ticker("005930", "KRX", "synthetic", **kwargs)


def test_versions_and_exact_return_type() -> None:
    assert native.CONTRACT_VERSION == 6
    assert core_version() == "0.1.0"
    assert type(quote()) is Ticker
    assert not hasattr(quote(), "to_dict")
    assert not hasattr(quote(), "__dict__")


def test_all_fields_equal_existing_python_constructor() -> None:
    values = dict(last="70500.00", open="70000", high="71000", low="69000",
                  previous_close="69800", bid="70400", ask="70600")
    actual = quote(**values, volume=0, timestamp=None, retrieved_at=1793113200000)
    expected = Ticker(
        "005930", "KRX", "synthetic", Decimal("70500.00"),
        open=Decimal("70000"), high=Decimal("71000"), low=Decimal("69000"),
        previous_close=Decimal("69800"), bid=Decimal("70400"), ask=Decimal("70600"),
        volume=0, timestamp=None, retrieved_at=1793113200000,
    )
    assert actual == expected and hash(actual) == hash(expected)
    for field in fields(Ticker):
        assert getattr(actual, field.name) == getattr(expected, field.name)
        with pytest.raises(FrozenInstanceError):
            setattr(actual, field.name, None)
    assert actual.info == {}


def test_every_sparse_price_and_integer_combination_matches_ticker_defaults() -> None:
    prices = {name: f"{index}.00" for index, name in enumerate(PRICE_FIELDS)}
    values = {**prices, "volume": 0, "timestamp": 1, "retrieved_at": 2}
    defaults = Ticker("005930", "KRX", "synthetic", None)
    for mask in range(1 << len(values)):
        supplied = {key: value for bit, (key, value) in enumerate(values.items()) if mask & (1 << bit)}
        actual = quote(**supplied)
        assert type(actual) is Ticker
        for field in fields(Ticker):
            name = field.name
            value = getattr(actual, name)
            if name in prices and name in supplied:
                assert value.as_tuple() == Decimal(prices[name]).as_tuple(), (mask, name)
            else:
                assert value == supplied.get(name, getattr(defaults, name)), (mask, name)


@pytest.mark.parametrize("field", PRICE_FIELDS)
def test_price_precision_and_scale_preserved(field: str) -> None:
    text = "9007199254740993.1234567890123456789012345678900"
    with localcontext() as ctx:
        ctx.prec = 6
        value = getattr(quote(**{field: text}), field)
        assert value.as_tuple() == Decimal(text).as_tuple()


@pytest.mark.parametrize("field", PRICE_FIELDS)
@pytest.mark.parametrize("bad", ["-0", "-1", "+1", "NaN", "sNaN", "Infinity", "1e3", "1.", ".1", " 1", "１", "\ud800"])
def test_bad_price_text_rejected(field: str, bad: str) -> None:
    with pytest.raises((ValueError, UnicodeError)):
        quote(**{field: bad})


@pytest.mark.parametrize("bad", [True, 1, 1.5, Decimal("1"), b"1"])
def test_price_wire_types_not_coerced(bad: object) -> None:
    with pytest.raises(TypeError):
        quote(last=bad)


@pytest.mark.parametrize("field", ["volume", "timestamp", "retrieved_at"])
@pytest.mark.parametrize("bad", [True, -1, 2**64, 1.0, "1"])
def test_integer_type_and_bounds(field: str, bad: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        quote(**{field: bad})


@pytest.mark.parametrize("field", ["volume", "timestamp", "retrieved_at"])
def test_zero_none_and_u64_max_are_distinct(field: str) -> None:
    for value in [None, 0, 2**64 - 1]:
        assert getattr(quote(**{field: value}), field) == value


@pytest.mark.parametrize("symbol", ["", "005 930", "005930\n", "\u200b005930", "종목"])
def test_private_ascii_identifier_boundary(symbol: str) -> None:
    with pytest.raises(ValueError):
        build_ticker(symbol, "KRX", "synthetic")


def test_alphanumeric_symbol_and_composite_provenance() -> None:
    assert build_ticker("0101N0", "KRX", "synthetic").symbol == "0101N0"
    with pytest.raises(ValueError):
        build_ticker("005930", "BROKER_COMPOSITE", "synthetic")
    ticker = build_ticker("005930", "BROKER_COMPOSITE", "synthetic", scope_description="synthetic scope")
    assert ticker.scope_description == "synthetic scope"


@pytest.mark.parametrize("scope", [
    "", " ", " scope", "scope ", "a\u200bb", "a\u2028b", "a\u2029b", "a\u00a0b", "a\u2066b",
])
def test_hidden_scope_is_rejected_at_both_boundaries(scope: str) -> None:
    for construct in (Ticker, build_ticker):
        with pytest.raises(ValueError):
            construct("005930", "BROKER_COMPOSITE", "synthetic", last=None, scope_description=scope)


@pytest.mark.parametrize("scope", ["국내 통합 시세", "quote '\"\\", "é"])
def test_display_scope_is_preserved(scope: str) -> None:
    args = ("005930", "BROKER_COMPOSITE", "synthetic")
    assert build_ticker(*args, scope_description=scope) == Ticker(
        *args, last=None, scope_description=scope
    )


def test_native_scope_needs_individually_displayable_scalars() -> None:
    assert Ticker("005930", "KRX", "synthetic", None, scope_description="e\u0301")
    with pytest.raises(ValueError):
        quote(scope_description="e\u0301")


def test_errors_do_not_echo_price_or_accept_upstream_metadata() -> None:
    with pytest.raises(ValueError) as error:
        quote(last="secret-synthetic-value")
    assert "secret-synthetic-value" not in str(error.value)
    with pytest.raises(TypeError):
        native._build_ticker("005930", "KRX", "synthetic", info={"access_token": "x"})


def test_native_entry_point_cannot_bypass_integer_checks() -> None:
    with pytest.raises(TypeError):
        native._build_ticker("005930", "KRX", "synthetic", volume=True)
