"""ADR 0046. US cash and shares of a Meritz account. Synthetic values, every connection is a mock."""

import asyncio
from dataclasses import replace
from decimal import Decimal

import pytest

import ktradelink as kt
from ktradelink import _https_transport as wire
from ktradelink._account import plan_account
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.engine import BrokerEngine
from ktradelink.models import Balance, Position
from tests.test_meritz_client import DEVICE, MESSAGE, NAMED, TOKEN, credentials
from tests.test_meritz_reads import READS, ROW, answer, client, fails, replies
from tests.test_meritz_wire import setup_wire
from tests.test_public_fetch_ticker import serve

CASH = {"crcd": "USD", "stnd_deps_camt": "17534.1900", "exrt": "1338.2000", "stnd_evdn_camt": "0.0000",
        "othr_crnc_evdn_camt": "0.0000", "pcur_oder_able_camt": "99999999.0000",
        "oder_crnc_oder_able_camt": "85341.5000", "camt": "0.0000", "frcr_amt": "1.000"}
HELD = {"prod_cls_name": "일반", "rmnd_clcd": "1", "ovrs_stck_mrkt_tr_cls_code": "01", "crcd": "USD",
        "iscd": "ZZZQ.OQ", "isnm": "가상전자", "rmnd_dqty": "3.0000000000",
        "seln_able_dqty": "2.0000000000", "avrg_unpr": "247.108400", "vltn_prls_camt": "-.9900",
        "vltn_ert": "-0.4000", "psnt_prc": "246.778400", "byov_camt": "741.3252",
        "frcr_vltn_amt": "740.335", "exrt": "1383.6000", "ovrs_stck_symb_iscd": "ZZZQ",
        "ovrs_exch_vndr_idno": "0537", "dcpn_loeq_ciph": 4, "loan_srno": 0}
YEN = {"crcd": "JPY"}
DATA = {"fetch_balance": answer([CASH], "5766"), "fetch_positions": answer([HELD], "5766")}


def test_dollars_and_shares_are_kept_as_reported(monkeypatch):
    held = [HELD, {**HELD, "crcd": "HKD"}, {**HELD, "rmnd_dqty": "0.1234567891", "seln_able_dqty": ".5"}]
    factory, sent = replies(monkeypatch, answer([{**CASH, **YEN}, CASH], "5766"), answer(held, "5766"))
    with client() as session:
        cash, positions = session.fetch_balance(venue="US"), session.fetch_positions(venue="US")
    assert cash == Balance("meritz", "live", Decimal("17534.19"), None, None, Decimal("85341.5"), None,
                           currency="USD")
    assert positions[0] == Position(
        "meritz", "live", "ZZZQ.OQ", "ZZZQ", "가상전자", 3, 2, Decimal("247.1084"),
        Decimal("246.7784"), Decimal("740.335"), Decimal("-0.99"), Decimal("-0.4"), currency="USD")
    assert type(positions[0].quantity) is int
    assert [(p.quantity, p.sellable_quantity) for p in positions[1:]] == [
        (Decimal("0.1234567891"), Decimal("0.5"))]
    for private in ("17534", "85341", "가상전자", "ZZZQ"):
        assert private not in repr((cash, positions))
    assert [c.request.call_args.args for c in sent] == [
        ("GET", "/trading/v1/overseas/orders/estimate?intg_marg_iqry_yn=N"),
        ("GET", "/accounts/v1/me/overseas/holdings")]
    for c in sent:
        assert c.request.call_args.kwargs["body"] is None
        assert c.request.call_args.kwargs["headers"] == {
            "authorization": "Bearer " + TOKEN["access_token"], "mac_address": DEVICE, **dict(NAMED)}
    assert {call.args[0] for call in factory.call_args_list} == {"openapi.imeritz.com"}


@pytest.mark.parametrize("payload", [
    answer([], "5766"), {"rsp_cd": "5820", "rsp_msg": MESSAGE}, answer([{**HELD, **YEN}], "5766")])
def test_no_us_shares_is_an_empty_list(monkeypatch, payload):
    replies(monkeypatch, payload)
    assert client().fetch_positions(venue="US") == ()


@pytest.mark.parametrize("method,payload,detail", [
    ("fetch_balance", answer([], "5766"), "data: NoDollarRow"),
    ("fetch_balance", {"rsp_cd": "5820", "rsp_msg": MESSAGE}, "data: NoDollarRow"),
    ("fetch_balance", answer([{**CASH, **YEN}], "5766"), "data: NoDollarRow"),
    ("fetch_balance", answer([CASH, CASH], "5766"), "crcd: DuplicateField"),
    ("fetch_balance", answer([{**CASH, "crcd": ""}], "5766"), "crcd: MissingField"),
    ("fetch_balance", answer([{**CASH, "stnd_deps_camt": ""}], "5766"), "stnd_deps_camt: MissingField"),
    ("fetch_balance", answer(CASH, "5766"), "data: MissingField"),
    ("fetch_positions", {"rsp_cd": "5766"}, "data: MissingField"),
    ("fetch_positions", answer([HELD, {**HELD, "crcd": None}], "5766"), "crcd: MissingField"),
    ("fetch_positions", answer([{**HELD, "iscd": ""}], "5766"), "iscd: MissingField"),
    ("fetch_positions", answer([{**HELD, "rmnd_dqty": ""}], "5766"), "rmnd_dqty: MissingField"),
    ("fetch_positions", answer([{**HELD, "rmnd_dqty": "1e3"}], "5766"), "rmnd_dqty: InvalidNumber"),
    ("fetch_positions", answer([{**HELD, "rmnd_dqty": 3}], "5766"), "rmnd_dqty: InvalidType"),
    ("fetch_positions", answer([{**HELD, "vltn_prls_camt": "NaN"}], "5766"),
     "vltn_prls_camt: InvalidNumber"),
])
def test_an_unclear_answer_fails_as_a_whole(monkeypatch, method, payload, detail):
    factory, _ = replies(monkeypatch, payload)
    error = fails(getattr(client(), method), venue="US")
    assert (type(error), error.reason, error.detail) == (
        kt.ResponseSchemaError, "quote_rejected_by_decoder", detail)
    assert factory.call_count == 2


@pytest.mark.parametrize("method", READS)
def test_more_pages_never_return_part_of_an_account(monkeypatch, method):
    replies(monkeypatch, {**DATA[method], "tr_cont": "1", "tr_cont_key": "A  "})
    assert type(fails(getattr(client(), method), venue="US")) is kt.IncompleteAccountData


def test_unreported_optional_values_are_none(monkeypatch):
    replies(monkeypatch, answer([{k: CASH[k] for k in ("crcd", "stnd_deps_camt")}], "5766"),
            answer([{k: HELD[k] for k in ("crcd", "iscd", "rmnd_dqty")}], "5766"))
    with client() as session:
        assert session.fetch_balance(venue="US").orderable_amount is None
        held, = session.fetch_positions(venue="US")
    assert (held.symbol, held.name, held.sellable_quantity, held.last, held.profit) == (None,) * 5


def test_the_domestic_list_still_leaves_us_rows_out(monkeypatch):
    replies(monkeypatch, answer([ROW, {**ROW, "iscd": "ZZZQ.OQ", "pros_trgt_cls_code": "J"}], "5766"))
    held, = client().fetch_positions()
    assert (held.symbol, held.currency) == ("005930", "KRW")


def test_only_the_two_reads_open_and_orders_stay_closed(monkeypatch):
    factory = serve(monkeypatch)
    for method in READS:
        assert fails(getattr(client(allow_account=False), method), venue="US").reason == (
            "account_access_not_enabled")
        for venue in ("NASDAQ", "us", None):
            assert isinstance(fails(getattr(client(), method), venue=venue), kt.KTradeLinkError)
    for method in ("fetch_open_orders", "fetch_fills"):
        assert type(fails(getattr(client(), method), venue="US")) is kt.UnsupportedCapability
        with pytest.raises(ValueError):
            plan_account("meritz", "live", method, venue="US")
    order = fails(client().create_order, "KO", "buy", 1, order_type="limit", price=1, venue="US")
    assert type(order) is kt.UnsupportedCapability
    assert type(fails(client().cancel_order, "123456789", "KO", venue="US")) is kt.UnsupportedCapability
    for environment, symbol, venue in (("paper", None, "US"), ("live", "KO", "US"), ("live", None, "NYSE")):
        with pytest.raises(ValueError):
            plan_account("meritz", environment, "fetch_positions", symbol, venue=venue)
    factory.assert_not_called()


@pytest.mark.parametrize("method", READS)
@pytest.mark.parametrize("change", [
    {"path": "/trading/v1/overseas/orders/buy"}, {"method": "POST"}, {"query": (("acno", "1"),)},
    {"venue": "KRX"}, {"venue": "NYSE"}, {"environment": "paper"}, {"json_body": "{}"},
])
def test_transport_accepts_only_the_two_requests(method, change):
    identity, provider, cache = setup_wire()
    cache.put(provider, provider.load(identity), access_token="TEST", expires_at_ms=200, now_ms=1)
    plan = plan_account("meritz", "live", method, venue="US")
    assert wire.build_quote_request(plan, identity, provider, cache, now_ms=2).source == plan
    with pytest.raises(wire.TransportError):
        wire.build_quote_request(replace(plan, **change), identity, provider, cache, now_ms=2)


def test_sync_and_async_engines_read_the_same_values(monkeypatch):
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("meritz-test", 0))
    options = dict(credentials=credentials(), allow_network=True, accept_unverified=True,
                   allow_account=True)
    replies(monkeypatch, *DATA.values())
    with BrokerEngine(environment="live") as engine:
        engine.add_broker("meritz", **options)
        expected = (engine.fetch_balance("meritz", venue="US"), engine.fetch_positions("meritz", venue="US"))

    async def run():
        async with AsyncBrokerEngine(environment="live") as engine:
            engine.add_broker("meritz", **options)
            return (await engine.fetch_balance("meritz", venue="US"),
                    await engine.fetch_positions("meritz", venue="US"))

    replies(monkeypatch, *DATA.values())
    assert asyncio.run(run()) == expected and expected[0].currency == "USD"
