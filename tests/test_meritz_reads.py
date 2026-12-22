"""ADR 0038. Meritz daily bars and account reads. Synthetic values, every connection is a mock."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

import ktradelink as kt
from ktradelink import _https_transport as wire
from ktradelink._account import plan_account
from ktradelink._meritz_daily import plan_extended_daily
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.diagnostics import diagnose
from ktradelink.engine import BrokerEngine
from ktradelink.models import Balance, Position
from tests.test_meritz_client import DEVICE, MESSAGE, NAMED, TOKEN, clean, credentials
from tests.test_meritz_wire import setup_wire
from tests.test_public_fetch_ticker import body, connection, serve

KST = timezone(timedelta(hours=9))
DAMAGED = "0000\0\0"


def ms(month, day, year=2026):
    return int(datetime(year, month, day, tzinfo=KST).timestamp()) * 1000


FRI_TO_MON = dict(since=ms(12, 18), until=ms(12, 22), adjustment="adjusted", session="extended")
BAR = {"date": "20261221", "oprc": 1010, "hprc": 1030, "lprc": 990, "stck_clpr": 1000,
       "prdy_vrss_sign": "5", "prdy_vrss": -10, "acml_vol": 5_000_000_000, "tday_rltv": "1.00"}
FRIDAY = {**BAR, "date": "20261218", "acml_vol": 0}
CASH = {"tfam": 17534, "d1_aft_tfam": -1200, "d2_aft_tfam": 12550, "drng_able_amt": 0,
        "oder_able_cash_amt": 85341, "oder_able_sbsn_amt": 171, "cntg_rflc_morg_rate": "0.00000"}
ROW = {"iscd": "A005930", "isnm": "가상전자", "pros_trgt_cls_code": "1", "mksc_cls_name": "주식일반",
       "rmnd_qty": 3, "byng_unpr": "1000.50", "psnt_prc": "900.000000", "vltn_amt": 2700,
       "vltn_prls_amt": -310, "ert": "-10.33000", "hldn_issu_rmnd_qty": "0.00000"}
READS = ("fetch_balance", "fetch_positions")


def answer(data, code="0000", **root):
    return {"data": data, "rsp_cd": code, "rsp_msg": MESSAGE, "tr_cont": "0", **root}


DATA = {"fetch_balance": answer(CASH, "5766"), "fetch_positions": answer([ROW], "5766")}


def client(**options):
    return kt.connect("meritz", environment="live", credentials=credentials(), **(dict(
        allow_network=True, accept_unverified=True, allow_account=True) | options))


def replies(monkeypatch, *payloads):
    connections = [connection(data=body(TOKEN)), *(connection(data=body(p)) for p in payloads)]
    return serve(monkeypatch, *connections), connections[1:]


def fails(call, *args, **options):
    with pytest.raises(kt.KTradeLinkError) as caught:
        call(*args, **options)
    clean(caught.value)
    for private in ("17534", "85341", "가상전자", "A005930"):
        assert private not in repr((caught.value, vars(caught.value)))
    return caught.value


@pytest.mark.parametrize("code", ["0000", DAMAGED])
def test_daily_bars_are_labeled_extended_and_oldest_first(monkeypatch, code):
    factory, (sent,) = replies(monkeypatch, answer([BAR, FRIDAY], code))
    first, last = client().fetch_ohlcv("005930", **FRI_TO_MON)
    assert (first.session_date, last.session_date) == ("2026-12-18", "2026-12-21")
    assert (last.open, last.high, last.low, last.close) == tuple(map(Decimal, (1010, 1030, 990, 1000)))
    assert (last.volume, first.volume) == (5_000_000_000, 0)
    assert (last.broker, last.venue, last.session, last.adjustment, last.timestamp) == (
        "meritz", "KRX", "extended", "adjusted", ms(12, 21))
    assert sent.request.call_args.args == (
        "GET", "/market/v1/candles/days?mrkt_div_code=J&iscd=005930&mod_stpr_cls_code=0"
        "&from=20261218&to=20261221")
    assert sent.request.call_args.kwargs["headers"] == {
        "authorization": "Bearer " + TOKEN["access_token"], "mac_address": DEVICE, **dict(NAMED)}
    assert factory.call_count == 2


def test_the_session_must_be_named_and_never_mixes(monkeypatch):
    factory = serve(monkeypatch)
    session = client()
    for change in ({"session": "regular"}, {"adjustment": "raw"}):
        assert fails(session.fetch_ohlcv, "005930", **FRI_TO_MON | change).reason == (
            "daily_route_not_enabled")
    default = {key: value for key, value in FRI_TO_MON.items() if key != "session"}
    assert type(fails(session.fetch_ohlcv, "005930", **default)) is kt.UnsupportedCapability
    kiwoom = kt.connect("kiwoom", environment="paper", credentials=kt.Credentials("K", "S"))
    assert fails(kiwoom.fetch_ohlcv, "005930", **FRI_TO_MON).reason == "daily_route_not_enabled"
    factory.assert_not_called()


def test_daily_range_is_checked_before_anything_is_sent(monkeypatch):
    factory = serve(monkeypatch)
    session = client()
    weekend = FRI_TO_MON | dict(since=ms(12, 19), until=ms(12, 21))
    assert session.fetch_ohlcv("005930", **weekend) == ()
    year = FRI_TO_MON | dict(since=ms(12, 20, 2025))
    assert type(fails(session.fetch_ohlcv, "005930", **year)) is kt.InvalidParameter
    whole = plan_extended_daily("meritz", "005930", venue="KRX", environment="live",
                                since_ms=ms(12, 21, 2025), until_ms=ms(12, 22), limit=None)
    assert dict(whole.query)["from"] == "20251221" and dict(whole.query)["to"] == "20261221"
    for bad in (dict(broker="kiwoom"), dict(venue="NXT"), dict(environment="paper")):
        options = dict(broker="meritz", symbol="005930", venue="KRX", environment="live",
                       since_ms=0, until_ms=1, limit=None)
        with pytest.raises(ValueError):
            plan_extended_daily(**options | bad)
    factory.assert_not_called()


@pytest.mark.parametrize("payload,reason,detail", [
    (answer([BAR]), "daily_coverage_unproven", None),
    (answer([]), "daily_coverage_unproven", None),
    (answer([BAR], tr_cont="1", tr_cont_key="2026 "), "daily_more_pages_indicated", None),
    (answer([{**BAR, "date": "20261222"}, BAR, FRIDAY]), "daily_page_dates_invalid", None),
    (answer([BAR, BAR, FRIDAY]), "daily_page_dates_invalid", None),
    (answer([BAR, {**BAR, "date": "20261220"}, FRIDAY]), "daily_bar_on_closure", None),
    (answer(None), "quote_rejected_by_decoder", "data: MissingField"),
    (answer([1]), "quote_rejected_by_decoder", "data: InvalidRow"),
    (answer([{**BAR, "date": "20261232"}]), "quote_rejected_by_decoder", "date: InvalidTimestamp"),
    (answer([{**BAR, "date": 20261221}]), "quote_rejected_by_decoder", "date: InvalidType"),
    (answer([{**BAR, "oprc": None}]), "quote_rejected_by_decoder", "oprc: MissingField"),
    (answer([{**BAR, "hprc": 1030.5}]), "quote_rejected_by_decoder", "hprc: InvalidType"),
    (answer([{**BAR, "lprc": True}]), "quote_rejected_by_decoder", "lprc: InvalidType"),
    (answer([{**BAR, "stck_clpr": 10**19}]), "quote_rejected_by_decoder", "stck_clpr: InvalidNumber"),
    (answer([{**BAR, "acml_vol": ""}]), "quote_rejected_by_decoder", "acml_vol: MissingField"),
    (answer([{**BAR, "oprc": -1010}]), "quote_rejected_by_decoder", None),
    (answer([BAR, FRIDAY], "5766"), "quote_status_not_success", "rsp_cd: 5766"),
])
def test_daily_page_never_returns_part_of_a_range(monkeypatch, payload, reason, detail):
    factory, _ = replies(monkeypatch, payload)
    error = fails(client().fetch_ohlcv, "005930", **FRI_TO_MON)
    assert error.reason == reason
    if payload["rsp_cd"] == "0000":
        assert error.detail == detail
    assert error.delivery is kt.DeliveryState.RESPONSE_RECEIVED and factory.call_count == 2


def test_older_rows_and_limit_follow_the_shared_rules(monkeypatch):
    older = {**BAR, "date": "20261217"}
    replies(monkeypatch, answer([BAR, FRIDAY, older], tr_cont="1"))
    bar, = client().fetch_ohlcv("005930", limit=1, **FRI_TO_MON)
    assert bar.session_date == "2026-12-18"


def test_balance_and_positions_keep_reported_values(monkeypatch):
    overseas = {**ROW, "iscd": "MU.OQ", "pros_trgt_cls_code": "J", "mksc_cls_name": "해외주식"}
    rows = [ROW, overseas, {**ROW, "rmnd_qty": 2}, {**ROW, "iscd": "KR0000000000"}]
    factory, sent = replies(monkeypatch, DATA["fetch_balance"], answer(rows, "5766"))
    with client() as session:
        cash, held = session.fetch_balance(), session.fetch_positions()
    assert cash == Balance("meritz", "live", Decimal(17534), Decimal(-1200), Decimal(12550),
                           Decimal(85341), Decimal(0))
    assert held[0] == Position(
        "meritz", "live", "A005930", "005930", "가상전자", 3, None, Decimal("1000.50"),
        Decimal(900), Decimal(2700), Decimal(-310), Decimal("-10.33"))
    assert [(p.broker_symbol, p.symbol, p.quantity) for p in held] == [
        ("A005930", "005930", 3), ("A005930", "005930", 2), ("KR0000000000", None, 3)]
    for private in ("17534", "85341", "가상전자", "005930"):
        assert private not in repr((cash, held))
    assert [c.request.call_args.args for c in sent] == [
        ("GET", "/accounts/v1/me/deposit"),
        ("GET", "/accounts/v1/me/holdings?nthn_rmnd_incu_yn=N")]
    for c in sent:
        assert c.request.call_args.kwargs["body"] is None
        assert c.request.call_args.kwargs["headers"] == {
            "authorization": "Bearer " + TOKEN["access_token"], "mac_address": DEVICE, **dict(NAMED)}
    assert factory.call_count == 3
    assert {call.args[0] for call in factory.call_args_list} == {"openapi.imeritz.com"}


@pytest.mark.parametrize("kind,problem", [
    ("missing", "MissingField"), (None, "MissingField"), ("", "MissingField"),
    ("J ", "InvalidValue"), ("j", "InvalidValue"), ("2", "InvalidValue"),
    (1, "InvalidType"), (True, "InvalidType"),
])
def test_an_unclassified_holding_refuses_the_whole_list(monkeypatch, kind, problem):
    unclear = {**ROW, "iscd": "MU.OQ", "rmnd_qty": 0, "psnt_prc": "123.45"}
    del unclear["pros_trgt_cls_code"]
    if kind != "missing":
        unclear["pros_trgt_cls_code"] = kind
    factory, _ = replies(monkeypatch, answer([ROW, unclear], "5766"))
    error = fails(client().fetch_positions)
    assert (type(error), error.reason, error.detail) == (
        kt.ResponseSchemaError, "quote_rejected_by_decoder", f"pros_trgt_cls_code: {problem}")
    assert factory.call_count == 2


@pytest.mark.parametrize("payload", [
    answer([], "5766"), answer([], "5820"), {"rsp_cd": "5820", "rsp_msg": MESSAGE},
    {"rsp_cd": "5822", "rsp_msg": MESSAGE, "data": None}, answer([], "0000", tr_cont=""),
])
def test_an_empty_account_has_no_positions(monkeypatch, payload):
    replies(monkeypatch, payload)
    assert client().fetch_positions() == ()


def test_a_no_data_code_does_not_hide_data(monkeypatch):
    replies(monkeypatch, answer(CASH, "5820"), answer([ROW], "5820"))
    with client() as session:
        assert session.fetch_balance().deposit == 17534 and len(session.fetch_positions()) == 1


@pytest.mark.parametrize("empty", [None, "", "missing"])
def test_unreported_optional_values_are_none(monkeypatch, empty):
    def strip(data, keep):
        return {k: v if k in keep else empty for k, v in data.items() if k in keep or empty != "missing"}

    replies(monkeypatch, answer(strip(CASH, ("tfam",)), "5766"),
            answer([strip(ROW, ("iscd", "rmnd_qty", "pros_trgt_cls_code"))], "5766"))
    with client() as session:
        assert session.fetch_balance() == Balance(
            "meritz", "live", Decimal(17534), None, None, None, None)
        assert session.fetch_positions() == (Position(
            "meritz", "live", "A005930", "005930", None, 3, None, None, None, None, None, None),)


@pytest.mark.parametrize("root,cls,reason", [
    ({"rsp_cd": "5762", "tr_cont": "1"}, kt.IncompleteAccountData, "account_more_pages_indicated"),
    ({"rsp_cd": "5762"}, kt.IncompleteAccountData, "account_more_pages_indicated"),
    ({"tr_cont": "1"}, kt.IncompleteAccountData, "account_more_pages_indicated"),
    ({"tr_cont": "2"}, kt.ResponseSchemaError, "account_continuation_invalid"),
    ({"tr_cont": 1}, kt.ResponseSchemaError, "account_continuation_invalid"),
])
@pytest.mark.parametrize("method", READS)
def test_more_pages_never_return_part_of_an_account(monkeypatch, method, root, cls, reason):
    factory, _ = replies(monkeypatch, {**DATA[method], **root})
    error = fails(getattr(client(), method))
    assert (type(error), error.reason) == (cls, reason)
    assert diagnose(error).code == reason and factory.call_count == 2


@pytest.mark.parametrize("method,payload,detail", [
    ("fetch_balance", {"rsp_cd": "5820"}, "data: MissingField"),
    ("fetch_balance", answer([], "5766"), "data: MissingField"),
    ("fetch_balance", answer({**CASH, "tfam": None}, "5766"), "tfam: MissingField"),
    ("fetch_balance", answer({**CASH, "tfam": 1.5}, "5766"), "tfam: InvalidType"),
    ("fetch_balance", answer({**CASH, "drng_able_amt": False}, "5766"), "drng_able_amt: InvalidType"),
    ("fetch_positions", {"rsp_cd": "5766"}, "data: MissingField"),
    ("fetch_positions", answer({}, "5766"), "data: MissingField"),
    ("fetch_positions", answer([ROW, {**ROW, "iscd": ""}], "5766"), "iscd: MissingField"),
    ("fetch_positions", answer([{**ROW, "rmnd_qty": None}], "5766"), "rmnd_qty: MissingField"),
    ("fetch_positions", answer([{**ROW, "rmnd_qty": "1.5"}], "5766"), "rmnd_qty: InvalidNumber"),
    ("fetch_positions", answer([{**ROW, "ert": "NaN"}], "5766"), "ert: InvalidNumber"),
])
def test_malformed_account_values_fail_as_a_whole(monkeypatch, method, payload, detail):
    replies(monkeypatch, payload)
    error = fails(getattr(client(), method))
    assert (type(error), error.reason, error.detail) == (
        kt.ResponseSchemaError, "quote_rejected_by_decoder", detail)


@pytest.mark.parametrize("method", READS)
@pytest.mark.parametrize("code", [DAMAGED, "57\x0066", "0001"])
def test_account_status_must_be_readable(monkeypatch, method, code):
    replies(monkeypatch, {**DATA[method], "rsp_cd": code})
    assert fails(getattr(client(), method)).reason == "quote_status_not_success"


@pytest.mark.parametrize("read", [*READS, "fetch_ohlcv"])
@pytest.mark.parametrize("status", [200, 500])
@pytest.mark.parametrize("code,kind,drop", [
    ("EGW00123", kt.AuthenticationError, True), ("EGW00201", kt.RateLimitExceeded, False),
    ("IGW50024", kt.BrokerRejected, False),
])
def test_refusals_keep_the_code_and_never_retry(monkeypatch, read, status, code, kind, drop):
    refusal = {"rsp_cd": code, "rsp_msg": MESSAGE + DEVICE, "rsp_sub_msg": MESSAGE}
    factory = serve(monkeypatch, connection(data=body(TOKEN)), connection(status, body(refusal)))
    session = client()
    args = (("005930",), FRI_TO_MON) if read == "fetch_ohlcv" else ((), {})
    error = fails(getattr(session, read), *args[0], **args[1])
    assert (type(error), error.detail, error.stage) == (kind, f"rsp_cd: {code}", "quote")
    assert factory.call_count == 2 and bool(session._reusable_token()) is not drop


def test_account_needs_its_own_opt_in_and_orders_stay_closed(monkeypatch):
    factory = serve(monkeypatch)
    session = client(allow_account=False)
    for method in READS:
        assert fails(getattr(session, method)).reason == "account_access_not_enabled"
        assert type(fails(getattr(client(allow_network=False), method))) is kt.NetworkDisabled
    for method in ("fetch_open_orders", "fetch_fills"):
        assert type(fails(getattr(client(), method))) is kt.UnsupportedCapability
        with pytest.raises(ValueError):
            plan_account("meritz", "live", method)
    assert type(fails(client().create_order, "005930", "buy", 1, order_type="market")) is (
        kt.UnsupportedCapability)
    assert fails(client, allow_orders=True).reason == "order_route_not_enabled"
    for broker, environment, symbol in (("meritz", "paper", None), ("meritz", "live", "005930")):
        with pytest.raises(ValueError):
            plan_account(broker, environment, "fetch_positions", symbol)
    factory.assert_not_called()


@pytest.mark.parametrize("change", [
    {"path": "/trading/v1/orders"}, {"method": "POST"}, {"query": (("acno", "1"),)},
    {"environment": "paper"}, {"origin": "https://api.kiwoom.com"}, {"json_body": "{}"},
])
@pytest.mark.parametrize("kind", ["account", "daily"])
def test_transport_accepts_only_the_reviewed_requests(change, kind):
    identity, provider, cache = setup_wire()
    cache.put(provider, provider.load(identity), access_token="TEST", expires_at_ms=200, now_ms=1)
    plan = plan_account("meritz", "live", "fetch_balance") if kind == "account" else (
        plan_extended_daily("meritz", "005930", venue="KRX", environment="live",
                            since_ms=ms(12, 18), until_ms=ms(12, 22), limit=None))
    assert wire.build_quote_request(plan, identity, provider, cache, now_ms=2).source == plan
    with pytest.raises(wire.TransportError):
        wire.build_quote_request(replace(plan, **change), identity, provider, cache, now_ms=2)


def test_sync_and_async_engines_read_the_same_values(monkeypatch):
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("meritz-test", 0))
    payloads = [answer([BAR, FRIDAY]), *DATA.values()]
    options = dict(credentials=credentials(), allow_network=True, accept_unverified=True,
                   allow_account=True)
    replies(monkeypatch, *payloads)
    with BrokerEngine(environment="live") as engine:
        engine.add_broker("meritz", **options)
        expected = (engine.fetch_ohlcv("meritz", "005930", **FRI_TO_MON),
                    engine.fetch_balance("meritz"), engine.fetch_positions("meritz"))

    async def run():
        async with AsyncBrokerEngine(environment="live") as engine:
            engine.add_broker("meritz", **options)
            return (await engine.fetch_ohlcv("meritz", "005930", **FRI_TO_MON),
                    await engine.fetch_balance("meritz"), await engine.fetch_positions("meritz"))

    factory, _ = replies(monkeypatch, *payloads)
    assert asyncio.run(run()) == expected and factory.call_count == 4
    assert [len(expected[0]), len(expected[2])] == [2, 1]
