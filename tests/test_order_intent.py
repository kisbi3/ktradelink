"""Synthetic offline order descriptions only."""

import http.client
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
from uuid import UUID

import pytest

import ktradelink as kt
from ktradelink.orders import OrderIntent, OrderRef, OrderReport, OrderStatus

REF = OrderRef(broker="kis", environment="paper", symbol="005930", venue="KRX",
               local_id=UUID(int=1))
TARGET = replace(REF, local_id=UUID(int=2))


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def fail(*a, **kw):
        pytest.fail("unexpected broker access")
    monkeypatch.setattr(http.client, "HTTPSConnection", fail)
    monkeypatch.setattr(kt, "connect", fail)


@pytest.mark.parametrize("broker", ["kis", "kiwoom", "ls", "db", "toss", "meritz"])
def test_common_values_do_not_add_broker_capabilities(broker):
    before = kt.capabilities(broker)
    ref = replace(REF, broker=broker)
    price = Decimal("12345678901234567890123456789.012300")
    buy = OrderIntent(ref=ref, action="buy", quantity=4, order_type="limit", limit_price=price)
    assert buy.limit_price.as_tuple() == price.as_tuple()
    assert not hasattr(buy, "__dict__")
    with pytest.raises(FrozenInstanceError):
        buy.quantity = 5
    assert str(ref.local_id) not in repr(buy)
    assert OrderIntent(ref=ref, action="sell", order_type="market", quantity=1).limit_price is None
    target = replace(TARGET, broker=broker)
    assert replace(buy, action="amend", target=target).target == target
    assert OrderIntent(ref=ref, action="cancel", target=target, quantity=2).quantity == 2
    assert kt.capabilities(broker) == before


@pytest.mark.parametrize("kwargs", [
    {"local_id": "raw"}, {"local_id": UUID(int=0)}, {"broker": "other"},
    {"environment": "demo"}, {"venue": "BROKER_COMPOSITE"}, {"venue": "NXT"},
    {"symbol": "A005930"}, {"symbol": " 005930"}, {"symbol": "005930_NX"},
    {"broker": "kiwoom", "symbol": "0101N0"},
])
def test_invalid_ref(kwargs):
    with pytest.raises(kt.KTradeLinkError):
        replace(REF, **kwargs)


@pytest.mark.parametrize("value", [True, 1.25, Decimal("1.3"), -1, 1 << 128, "PRIVATE_TEXT"])
def test_local_uuid_requires_a_nonzero_128_bit_integer(value):
    # Reproduce an invalid payload independently of the Python UUID constructor.
    identifier = UUID(int=2)
    object.__setattr__(identifier, "int", value)
    with pytest.raises(kt.InvalidParameter, match="invalid_local_order_reference") as caught:
        replace(REF, local_id=identifier)
    assert "PRIVATE_TEXT" not in repr(caught.value)
    assert caught.value.__context__ is None and caught.value.__cause__ is None


def test_incomplete_uuid_is_rejected_before_identity_comparison():
    identifier = UUID(int=2)
    object.__delattr__(identifier, "int")
    with pytest.raises(kt.InvalidParameter, match="invalid_local_order_reference"):
        replace(REF, local_id=identifier)


def test_local_uuid_keeps_the_full_nonzero_range_and_has_no_version_requirement():
    identifier = UUID(int=(1 << 128) - 1)
    ref = replace(REF, local_id=identifier)
    intent = OrderIntent(ref=ref, action="cancel", quantity=1, target=REF)
    assert intent.ref.local_id is identifier
    assert str(identifier) not in repr(intent)


@pytest.mark.parametrize("field,value,error", [
    ("broker", "other", kt.InvalidParameter),
    ("environment", "demo", kt.InvalidParameter),
    ("venue", "NXT", kt.InvalidVenue),
    ("symbol", "PRIVATE_TEXT", kt.InvalidSymbol),
    ("local_id", None, kt.InvalidParameter),
    ("local_id", UUID(int=0), kt.InvalidParameter),
])
def test_invalid_saved_references_cannot_supply_intentions_or_reports(field, value, error):
    ref = replace(TARGET)
    object.__setattr__(ref, field, value)
    with pytest.raises(error):
        OrderIntent(ref=ref, action="buy", order_type="market", quantity=1)
    with pytest.raises(error):
        OrderReport(ref=ref, status=OrderStatus.UNKNOWN)
    with pytest.raises(error):
        OrderIntent(ref=REF, action="amend", target=ref, order_type="market", quantity=1)
    with pytest.raises(error):
        OrderIntent(ref=REF, action="cancel", target=ref, quantity=1)


@pytest.mark.parametrize("field", ["broker", "environment", "venue", "symbol", "local_id"])
def test_incomplete_order_refs_use_static_boundary_errors(field):
    ref = replace(TARGET)
    object.__delattr__(ref, field)
    with pytest.raises(kt.InvalidParameter, match="invalid_order_reference"):
        OrderIntent(ref=ref, action="sell", order_type="market", quantity=1)
    with pytest.raises(kt.InvalidParameter, match="invalid_order_report"):
        OrderReport(ref=ref, status=OrderStatus.UNKNOWN)
    with pytest.raises(kt.InvalidParameter, match="invalid_order_target"):
        OrderIntent(ref=REF, action="cancel", target=ref, quantity=1)


def test_recheck_local_id_before_comparing_target():
    target = replace(TARGET, local_id=UUID(int=2))
    object.__setattr__(target.local_id, "int", Decimal("sNaN"))
    with pytest.raises(kt.InvalidParameter, match="invalid_local_order_reference"):
        OrderIntent(ref=REF, action="cancel", target=target, quantity=1)


@pytest.mark.parametrize("target", [
    None, REF, replace(TARGET, environment="live"), replace(TARGET, broker="ls"),
    replace(TARGET, symbol="000660"), "raw",
])
def test_target_is_distinct_and_scoped(target):
    with pytest.raises(kt.InvalidParameter):
        OrderIntent(ref=REF, action="cancel", quantity=2, target=target)


@pytest.mark.parametrize("price", [
    None, 1, 1.5, True, "12", Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity"),
    Decimal("-2"), Decimal("0.00"), Decimal("-0"),
])
def test_limit_price_never_rounded_or_unsigned(price):
    with pytest.raises(kt.InvalidParameter):
        OrderIntent(ref=REF, action="buy", quantity=2, order_type="limit", limit_price=price)


@pytest.mark.parametrize("kwargs", [
    {"quantity": True}, {"quantity": 0}, {"quantity": -1}, {"quantity": Decimal(1)},
    {"limit_price": Decimal(1)}, {"action": "other"}, {"action": "amend"}, {"target": TARGET},
    {"order_type": None}, {"action": "cancel", "target": TARGET},
    {"action": "cancel", "order_type": None, "target": TARGET, "limit_price": Decimal(1)},
])
def test_no_implicit_market_or_all_remaining(kwargs):
    intent = OrderIntent(ref=REF, action="sell", order_type="market", quantity=1)
    with pytest.raises(kt.InvalidParameter):
        replace(intent, **kwargs)


def test_unknown_outcome_never_becomes_execution_and_cancellation_preserves_fills():
    unknown = OrderReport(ref=REF, status=OrderStatus.UNKNOWN)
    assert unknown.cumulative_filled is unknown.ordered is unknown.remaining is None
    partial = replace(unknown, ordered=9, status=OrderStatus.PARTIALLY_FILLED, cumulative_filled=4)
    assert partial.remaining is None
    cancelled = replace(partial, status=OrderStatus.CANCELLED, remaining=0)
    assert cancelled.cumulative_filled == 4 and cancelled.remaining == 0
    assert replace(unknown, status=OrderStatus.FILLED).cumulative_filled is None


@pytest.mark.parametrize("action", ["amend", "cancel"])
@pytest.mark.parametrize("status", [OrderStatus.REJECTED, OrderStatus.UNKNOWN])
def test_change_request_report_does_not_rewrite_partial_target(action, status):
    partial = OrderReport(ref=TARGET, status=OrderStatus.PARTIALLY_FILLED, ordered=9,
                          cumulative_filled=3, remaining=6)
    options = dict(order_type="limit", limit_price=Decimal("12.30")) if action == "amend" else {}
    intent = OrderIntent(ref=REF, action=action, quantity=4, target=TARGET, **options)
    change = OrderReport(ref=intent.ref, status=status)
    assert change.ref != partial.ref and partial.ref == intent.target
    assert (change.ordered, change.cumulative_filled, change.remaining) == (None, None, None)
    assert (partial.status, partial.cumulative_filled, partial.remaining) == (
        OrderStatus.PARTIALLY_FILLED, 3, 6,
    )


@pytest.mark.parametrize("status", [OrderStatus.AMENDED, OrderStatus.CANCELLED])
@pytest.mark.parametrize("remaining", [None, 0, 2])
def test_reported_change_preserves_only_observed_quantities(status, remaining):
    report = OrderReport(ref=TARGET, status=status, ordered=9, cumulative_filled=3,
                         remaining=remaining)
    assert report.status is status and report.cumulative_filled == 3
    assert report.remaining == remaining
    assert replace(report, cumulative_filled=None).cumulative_filled is None
    with pytest.raises(kt.InvalidParameter, match="reported_shares_exceed_order"):
        replace(report, remaining=7)


@pytest.mark.parametrize(("status", "ordered", "filled", "left"), [
    ("filled", 5, 5, 0), (OrderStatus.FILLED, 1, 0, 0), (OrderStatus.FILLED, 5, 4, 0),
    (OrderStatus.FILLED, 5, None, 1), (OrderStatus.PARTIALLY_FILLED, 5, 5, None),
    (OrderStatus.PARTIALLY_FILLED, None, 0, None), (OrderStatus.UNKNOWN, 4, 3, 2),
    (OrderStatus.UNKNOWN, 1, True, None), (OrderStatus.UNKNOWN, 1, 0, -1),
    (OrderStatus.REJECTED, 5, 4, None), (OrderStatus.UNKNOWN, 2, None, 3),
])
def test_inconsistent_observations_are_rejected(status, ordered, filled, left):
    with pytest.raises(kt.InvalidParameter):
        OrderReport(ref=REF, status=status, ordered=ordered, cumulative_filled=filled, remaining=left)


def test_distinct_live_venues_cannot_reference_each_other():
    with pytest.raises(kt.InvalidParameter):
        OrderIntent(ref=replace(REF, environment="live"), action="cancel", quantity=1,
                    target=replace(TARGET, environment="live", venue="NXT"))
