"""ADR 0049. Caller-set caps on one order. Synthetic values, every connection is a mock."""

import asyncio
from decimal import Decimal

import pytest

import ktradelink as kt
from ktradelink._order import OrderLimits, order_limits
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.diagnostics import diagnose
from ktradelink.engine import BrokerEngine
from tests.test_kiwoom_bundle import KEY, OK, SECRET, reply
from tests.test_kiwoom_bundle import client as kiwoom
from tests.test_kiwoom_bundle import https as https  # noqa: PLC0414
from tests.test_meritz_client import credentials
from tests.test_meritz_orders import LIVE, NO, OPEN, accepted
from tests.test_meritz_reads import answer, replies
from tests.test_meritz_reads import client as meritz
from tests.test_public_fetch_ohlcv import token
from tests.test_public_fetch_ticker import serve

WON = {"order_type": "limit", "price": 50_000}
USD = {"order_type": "limit", "price": Decimal("50.25"), "venue": "NYSE"}
CAPS = ("max_order_quantity", "max_order_value", "max_order_value_usd")


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("limits-test", 0))


def refused(call, *args, **kwargs):
    with pytest.raises(kt.InvalidParameter) as caught:
        call(*args, **kwargs)
    assert caught.value.delivery is kt.DeliveryState.NOT_SENT
    return caught.value.reason


BLOCKED = [
    ({"max_order_quantity": 1}, ("005930", "buy", 2), WON, "order_quantity_above_limit"),
    ({"max_order_quantity": 1}, ("KO", "sell", 2), USD, "order_quantity_above_limit"),
    ({"max_order_value": 99_999}, ("005930", "buy", 2), WON, "order_value_above_limit"),
    ({"max_order_value": 99_999}, ("005930", "sell", 2), WON, "order_value_above_limit"),
    ({"max_order_value_usd": Decimal("100.4999")}, ("KO", "buy", 2), USD, "order_value_above_limit"),
    ({"max_order_value": 10**9}, ("KO", "buy", 1), USD, "order_value_limit_missing_for_currency"),
    ({"max_order_value": 10**9}, ("KO", "buy", 1), {**USD, "venue": "US"}, "order_value_limit_missing_for_currency"),
    ({"max_order_value_usd": 10**6}, ("005930", "buy", 1), WON, "order_value_limit_missing_for_currency"),
]


@pytest.mark.parametrize("caps,order,options,reason", BLOCKED)
@pytest.mark.parametrize("make", [lambda **k: meritz(**LIVE, **k), kiwoom], ids=["meritz", "kiwoom"])
def test_an_order_above_a_cap_sends_nothing(make, caps, order, options, reason, monkeypatch):
    factory = serve(monkeypatch)
    assert refused(make(**caps).create_order, *order, **options) == reason
    factory.assert_not_called()


def test_a_market_order_has_no_known_value(monkeypatch):
    factory = serve(monkeypatch)
    order = ("005930", "buy", 1)
    assert refused(kiwoom(max_order_value=10**9).create_order, *order,
                   order_type="market") == "market_order_value_unknown"
    assert refused(kiwoom(max_order_value_usd=1).create_order, *order,
                   order_type="market") == "order_value_limit_missing_for_currency"
    assert refused(kiwoom(max_order_quantity=1).create_order, "005930", "buy", 2,
                   order_type="market") == "order_quantity_above_limit"
    factory.assert_not_called()


@pytest.mark.parametrize("caps,order,options", [
    ({"max_order_quantity": 2, "max_order_value": 100_000}, ("005930", "buy", 2), WON),
    ({"max_order_value": Decimal(100_000)}, ("005930", "buy", 2), WON),
    ({"max_order_quantity": 2, "max_order_value_usd": Decimal("100.5")}, ("KO", "buy", 2), USD),
    ({}, ("005930", "buy", 10**9), WON),
])
def test_an_order_at_its_cap_is_sent(caps, order, options, monkeypatch):
    replies(monkeypatch, accepted())
    assert meritz(**LIVE, **caps).create_order(*order, **options).order_id == "7654321"


def test_market_orders_pass_a_share_cap(https):
    https.side_effect = [token(), reply({**OK, "ord_no": "0000139"}, "kt10000")]
    assert kiwoom(max_order_quantity=1).create_order(
        "005930", "buy", 1, order_type="market").order_id == "0000139"


@pytest.mark.parametrize("caps,reason", [
    ({"max_order_quantity": 1}, "order_quantity_above_limit"),
    ({"max_order_value": 101_999}, "order_value_above_limit"),
])
def test_an_amendment_is_checked_too(caps, reason, monkeypatch):
    factory = serve(monkeypatch)
    assert refused(meritz(**LIVE, **caps).amend_order, NO, "005930", 2, price=51_000) == reason
    assert refused(kiwoom(**caps).amend_order, "0000139", "005930", 2, price=51_000) == reason
    factory.assert_not_called()


@pytest.mark.parametrize("caps,reason", [
    ({"max_order_quantity": 1}, "order_quantity_above_limit"),
    ({"max_order_value_usd": Decimal("102.9999")}, "order_value_above_limit"),
    ({"max_order_value": 1}, "order_value_limit_missing_for_currency"),
])
def test_a_us_amendment_at_meritz_uses_the_listed_count(caps, reason, monkeypatch):
    factory, _ = replies(monkeypatch, answer([OPEN], "5766"))  # two shares left
    assert refused(meritz(**LIVE, **caps).amend_order, NO, "KO", price=Decimal("51.5"), venue="US") == reason
    assert factory.call_count == 2  # the token and the list, no order


@pytest.mark.parametrize("cap", CAPS)
def test_a_us_amendment_at_kiwoom_names_no_count_so_a_cap_refuses_it(cap, monkeypatch):
    factory = serve(monkeypatch)
    for venue in ("US", "NASDAQ"):
        assert refused(kiwoom(**{cap: 10**6}).amend_order, "000000282", "NVDA", price=1,
                       venue=venue) == "order_limit_needs_share_count"
    factory.assert_not_called()


def test_a_cancel_is_never_capped(https, monkeypatch):
    caps = {"max_order_quantity": 1, "max_order_value": 1}
    https.side_effect = [token(), reply({**OK, "ord_no": "0000140"}, "kt10003")]
    assert kiwoom(**caps).cancel_order("0000139", "005930", 500).action == "cancel"
    replies(monkeypatch, accepted())
    assert meritz(**LIVE, **caps).cancel_order(NO, "005930").action == "cancel"
    replies(monkeypatch, answer([OPEN], "5766"), accepted())
    assert meritz(**LIVE, **caps).cancel_order(NO, "KO", venue="US").action == "cancel"


@pytest.mark.parametrize("cap", CAPS)
@pytest.mark.parametrize("value", [0, -1, True, "1", 1.5, Decimal("NaN"), Decimal("Infinity"), Decimal("0.00001"),
                                   10**15])
def test_an_unusable_cap_is_refused(cap, value):
    assert refused(kiwoom, **{cap: value}) == "invalid_order_limit"


def test_share_and_won_caps_are_whole():
    assert order_limits(Decimal(1), None, None) is None
    assert order_limits(None, Decimal("0.5"), None) is None
    assert order_limits(3, 5, Decimal("0.5")) == OrderLimits(3, 5, Decimal("0.5"))


@pytest.mark.parametrize("cap", CAPS)
def test_a_cap_without_orders_is_a_mistake(cap):
    assert refused(kiwoom, orders=False, **{cap: 1}) == "order_limits_without_orders"


def test_the_value_is_compared_exactly():
    price, count = Decimal("9999999.9999"), 999_999_999_999
    limits = OrderLimits(usd=Decimal(price * count).to_integral_value() - 10**9)
    assert limits.refusal("buy", "NYSE", count, price) == "order_value_above_limit"
    third = OrderLimits(won=10**12 - 1)
    assert third.refusal("buy", "KRX", 3, 333_333_333_333) is None
    assert third.refusal("buy", "KRX", 2, 500_000_000_000) == "order_value_above_limit"


def test_reasons_are_diagnosed():
    for reason in {row[-1] for row in BLOCKED} | {"market_order_value_unknown", "order_limit_needs_share_count"}:
        assert diagnose(kt.InvalidParameter(reason)).code == reason


def test_every_entry_point_passes_the_caps_on(tmp_path, monkeypatch):
    factory = serve(monkeypatch)
    caps = {"max_order_quantity": 1, "max_order_value": 10_000, "max_order_value_usd": 5}
    order = ("005930", "buy", 1)
    (tmp_path / "1234_appkey.txt").write_text(KEY)
    (tmp_path / "1234_secretkey.txt").write_text(SECRET)
    with kt.open_broker("kiwoom", "paper", key_dir=tmp_path, allow_account=True, allow_orders=True,
                        **caps) as broker:
        assert broker._order_limits == OrderLimits(1, 10_000, Decimal(5))
        assert refused(broker.create_order, *order, **WON) == "order_value_above_limit"
    options = dict(credentials=credentials(), allow_network=True, accept_unverified=True, allow_account=True,
                   **LIVE, **caps)
    with BrokerEngine(environment="live") as engine:
        engine.add_broker("meritz", **options)
        assert refused(engine.create_order, "meritz", *order, **WON) == "order_value_above_limit"

    async def run():
        async with AsyncBrokerEngine(environment="live") as engine:
            engine.add_broker("meritz", **options)
            await engine.create_order("meritz", "KO", "buy", 1, **USD)
    assert refused(asyncio.run, run()) == "order_value_above_limit"
    factory.assert_not_called()
