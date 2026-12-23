"""ADR 0034. Synthetic amounts only. Every HTTPS connection is a mock."""

import asyncio
import http.client
import json
from dataclasses import replace
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

import ktradelink as kt
from ktradelink import _https_transport as transport
from ktradelink._account import plan_account
from ktradelink._credential_runtime import (
    CredentialIdentity,
    CredentialPair,
    InMemoryCredentialProvider,
    InMemoryTokenCache,
)
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.diagnostics import diagnose
from ktradelink.engine import BrokerEngine
from ktradelink.models import Balance, Position
from tests.test_public_fetch_ohlcv import KEY, SECRET, connection, token

MESSAGE = "SYNTHETIC_UPSTREAM_TEXT"
CASH = {
    "return_code": 0, "return_msg": MESSAGE, "entr": "000000000017534",
    "d1_entra": "-00000000001200", "d2_entra": "000000000012550",
    "ord_alow_amt": "000000000085341", "100stk_ord_alow_amt": "000000000012550",
    "pymn_alow_amt": "000000000000000",
}
ROW = {
    "stk_cd": "A005930", "stk_nm": "가상전자", "rmnd_qty": "000000000000003",
    "trde_able_qty": "000000000000001", "pur_pric": "000000000001000",
    "cur_prc": "-00000000900", "evlt_amt": "000000002700",
    "evltv_prft": "-00000000000310", "prft_rt": "-10.33",
}
METHODS = ("fetch_balance", "fetch_positions")
API = {"fetch_balance": "kt00001", "fetch_positions": "kt00018"}


def holdings(*rows):
    return {"return_code": 0, "return_msg": MESSAGE, "acnt_evlt_remn_indv_tot": list(rows)}


DATA = {"fetch_balance": CASH, "fetch_positions": holdings(ROW)}


def reply(method, data=None, *, flag="N", key="", **options):
    options.setdefault("api_id", API[method])
    return connection(DATA[method] if data is None else data, flag=flag, key=key, **options)


@pytest.fixture(autouse=True)
def https(monkeypatch):
    factory = MagicMock(side_effect=AssertionError("unexpected HTTPS connection"))
    monkeypatch.setattr(http.client, "HTTPSConnection", factory)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: 1798815600000)
    return factory


def client(broker="kiwoom", environment="paper", *, account=True, enabled=True, **options):
    return kt.connect(broker, environment=environment, credentials=kt.Credentials(KEY, SECRET),
                      allow_network=enabled, accept_unverified=enabled, allow_account=account,
                      **options)


def failure(session, method):
    with pytest.raises(kt.KTradeLinkError) as caught:
        getattr(session, method)()
    error = caught.value
    assert error.__cause__ is error.__context__ is None
    for private in (MESSAGE, KEY, SECRET, "SYNTHETIC_TOKEN", "17534", "가상전자"):
        assert private not in str(error) and private not in repr(error)
    return error


def test_balance_keeps_each_reported_amount(https):
    https.side_effect = [token(), reply("fetch_balance")]
    cash = client().fetch_balance()
    assert cash == Balance("kiwoom", "paper", Decimal(17534), Decimal(-1200), Decimal(12550),
                           Decimal(85341), Decimal(0))
    assert repr(cash) == str(cash) == object.__repr__(cash)  # Type and address only.


def test_positions_keep_rows_codes_and_signs(https):
    rows = [ROW, {**ROW, "rmnd_qty": "2"}, {**ROW, "stk_cd": "J52FW78"},
            {**ROW, "stk_cd": "0101N0"}, {**ROW, "stk_cd": "A0101N0"}, {**ROW, "stk_cd": "XX1"}]
    https.side_effect = [token(), reply("fetch_positions", holdings(*rows))]
    result = client().fetch_positions()
    assert result[0] == Position(
        "kiwoom", "paper", "A005930", "005930", "가상전자", 3, 1, Decimal(1000), Decimal(900),
        Decimal(2700), Decimal(-310), Decimal("-10.33"),
    )
    assert [(p.broker_symbol, p.symbol, p.quantity) for p in result] == [
        ("A005930", "005930", 3), ("A005930", "005930", 2), ("J52FW78", "52FW78", 3),
        ("0101N0", "0101N0", 3), ("A0101N0", "0101N0", 3), ("XX1", None, 3),
    ]
    # Type and address only. An address can contain any digits, so no value is searched for.
    assert all(repr(row) == object.__repr__(row) for row in result)


def test_unusual_values_are_not_judged(https):
    odd = {**ROW, "rmnd_qty": "-5", "trde_able_qty": "9", "evlt_amt": "1", "cur_prc": "0"}
    https.side_effect = [token(), reply("fetch_positions", holdings(odd))]
    position, = client().fetch_positions()
    assert (position.quantity, position.sellable_quantity, position.value, position.last) == (
        -5, 9, Decimal(1), Decimal(0))


@pytest.mark.parametrize("empty", ["", None, "missing"])
def test_unreported_optional_values_are_none(empty, https):
    def strip(data, keep):
        return {k: v if k in keep else empty for k, v in data.items()
                if k in keep or empty != "missing"}

    cash = strip(CASH, ("return_code", "entr"))
    row = strip(ROW, ("stk_cd", "rmnd_qty"))
    https.side_effect = [token(), reply("fetch_balance", cash),
                         reply("fetch_positions", holdings(row))]
    with client() as session:
        assert session.fetch_balance() == Balance(
            "kiwoom", "paper", Decimal(17534), None, None, None, None)
        assert session.fetch_positions() == (Position(
            "kiwoom", "paper", "A005930", "005930", None, 3, None, None, None, None, None, None),)


def test_empty_account_has_no_positions(https):
    https.side_effect = [token(), reply("fetch_positions", holdings())]
    assert client().fetch_positions() == ()


@pytest.mark.parametrize(("method", "data", "detail"), [
    ("fetch_balance", {"return_code": 0}, "entr: MissingField"),
    ("fetch_balance", {**CASH, "entr": 17534}, "entr: InvalidType"),
    ("fetch_balance", {**CASH, "entr": "--17534"}, "entr: InvalidNumber"),
    ("fetch_balance", {**CASH, "entr": "1,753"}, "entr: InvalidNumber"),
    ("fetch_balance", {**CASH, "d2_entra": "１"}, "d2_entra: InvalidNumber"),
    ("fetch_balance", {**CASH, "ord_alow_amt": " 1"}, "ord_alow_amt: InvalidNumber"),
    ("fetch_positions", {"return_code": 0}, "acnt_evlt_remn_indv_tot: MissingField"),
    ("fetch_positions", holdings([]), "acnt_evlt_remn_indv_tot: InvalidRow"),
    ("fetch_positions", holdings(ROW, {**ROW, "stk_cd": ""}), "stk_cd: MissingField"),
    ("fetch_positions", holdings({**ROW, "rmnd_qty": ""}), "rmnd_qty: MissingField"),
    ("fetch_positions", holdings({**ROW, "rmnd_qty": "1.5"}), "rmnd_qty: InvalidNumber"),
    ("fetch_positions", holdings({**ROW, "prft_rt": "NaN"}), "prft_rt: InvalidNumber"),
])
def test_malformed_values_fail_without_a_partial_result(method, data, detail, https):
    https.side_effect = [token(), reply(method, data)]
    error = failure(client(), method)
    assert (type(error), error.reason, error.detail) == (
        kt.ResponseSchemaError, "quote_rejected_by_decoder", detail)
    assert https.call_count == 2


@pytest.mark.parametrize(("flag", "key", "cls", "reason"), [
    ("Y", "NEXT", kt.IncompleteAccountData, "account_more_pages_indicated"),
    ("Y", "", kt.ResponseSchemaError, "account_continuation_invalid"),
    ("maybe", "", kt.ResponseSchemaError, "account_continuation_invalid"),
])
def test_more_holdings_never_return_part_of_the_list(flag, key, cls, reason, https):
    https.side_effect = [token(), reply("fetch_positions", flag=flag, key=key)]
    error = failure(client(), "fetch_positions")
    assert (type(error), error.reason, error.delivery) == (
        cls, reason, kt.DeliveryState.RESPONSE_RECEIVED)
    assert diagnose(error).code == reason
    assert https.call_count == 2


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("code,cls,reason", [
    (3, kt.BrokerRejected, "quote_status_not_success"),
    (8104, kt.UnsupportedCapability, "broker_paper_route_unsupported"),
    (1700, kt.RateLimitExceeded, "broker_rate_limit_exceeded"),
    ("0", kt.ResponseSchemaError, "quote_status_invalid"),
])
def test_broker_failures_are_not_retried(method, code, cls, reason, https):
    https.side_effect = [token(), reply(method, {**DATA[method], "return_code": code})]
    error = failure(client(), method)
    assert (type(error), error.reason) == (cls, reason)
    assert https.call_count == 2


@pytest.mark.parametrize("method", METHODS)
def test_rejected_token_is_dropped_and_wrong_api_id_is_refused(method, https):
    rejected = {"return_code": 3, "return_msg": "[8005:" + MESSAGE}
    https.side_effect = [token(), reply(method, rejected), token(), reply(method),
                         reply(method, api_id="ka10001")]
    with client() as session:
        assert failure(session, method).reason == "broker_token_rejected"
        assert getattr(session, method)()
        assert failure(session, method).reason == "quote_api_id_mismatch"
    assert https.call_count == 5


@pytest.mark.parametrize("method", METHODS)
def test_request_is_fixed_and_has_no_account_number(method, https):
    https.side_effect = [token(), sent := reply(method)]
    getattr(client(), method)()
    assert {call.args[0] for call in https.call_args_list} == {"mockapi.kiwoom.com"}
    sent.request.assert_called_once()
    verb, path = sent.request.call_args.args[:2]
    options = sent.request.call_args.kwargs
    headers = {name.lower(): value for name, value in dict(options["headers"]).items()}
    assert (verb, path) == ("POST", "/api/dostk/acnt")
    assert (headers["api-id"], headers["cont-yn"], headers["next-key"]) == (API[method], "N", "")
    assert json.loads(options["body"]) == (
        {"qry_tp": "3"} if method == "fetch_balance" else {"qry_tp": "1", "dmst_stex_tp": "KRX"})


@pytest.mark.parametrize("method", METHODS)
def test_live_reads_use_only_the_live_server(method, https):
    https.side_effect = [token(), sent := reply(method)]
    result = getattr(client(environment="live"), method)()
    assert {call.args[0] for call in https.call_args_list} == {"api.kiwoom.com"}
    row = result if method == "fetch_balance" else result[0]
    assert (row.broker, row.environment) == ("kiwoom", "live")
    sent.request.assert_called_once()


@pytest.mark.parametrize("method", METHODS)
def test_account_access_needs_its_own_opt_in(method, https):
    error = failure(client(account=False), method)
    assert (type(error), error.reason) == (kt.UnsupportedCapability, "account_access_not_enabled")
    assert type(failure(client(enabled=False), method)) is kt.NetworkDisabled
    closed = client()
    closed.close()
    assert type(failure(closed, method)) is kt.ClientClosed
    assert failure(client("kiwoom", "live", account=False), method).reason == (
        "account_access_not_enabled")
    assert failure(client("ls", "live", account=False), method).reason == "account_route_not_enabled"
    https.assert_not_called()


@pytest.mark.parametrize("broker,environment", [
    ("kis", "paper"), ("kis", "live"), ("ls", "live"), ("toss", "live"), ("meritz", "paper"),
])
def test_opt_in_is_refused_for_other_brokers(broker, environment, https):
    with pytest.raises(kt.UnsupportedCapability):
        client(broker, environment)
    with pytest.raises(kt.InvalidParameter):
        client(account=1)
    for method in METHODS:
        with pytest.raises(ValueError):
            plan_account(broker, environment, method)
    https.assert_not_called()


@pytest.mark.parametrize("change", [
    {"origin": "https://api.kiwoom.com"}, {"environment": "live"}, {"path": "/api/dostk/ordr"},
    {"account_method": "fetch_positions"}, {"account_method": "order"}, {"json_body": "{}"},
    {"public_headers": (("api-id", "kt10000"),)}, {"query": (("x", "1"),)},
])
def test_transport_accepts_only_the_reviewed_requests(change, https):
    provider, cache = InMemoryCredentialProvider(), InMemoryTokenCache()
    identity = CredentialIdentity("kiwoom", "paper", "test")
    pair = provider.put(identity, CredentialPair(KEY, SECRET))
    cache.put(provider, pair, access_token="SYNTHETIC_TOKEN", expires_at_ms=200, now_ms=1)
    plan = plan_account("kiwoom", "paper", "fetch_balance")
    assert transport.build_quote_request(plan, identity, provider, cache, now_ms=2).source == plan
    with pytest.raises(transport.TransportError) as caught:
        transport.build_quote_request(replace(plan, **change), identity, provider, cache, now_ms=2)
    assert caught.value.kind is transport.TransportFailure.INVALID_REQUEST
    https.assert_not_called()


def options():
    return dict(credentials=kt.Credentials(KEY, SECRET), allow_network=True,
                accept_unverified=True, allow_account=True)


def test_sync_and_async_engines_share_one_token(https, monkeypatch):
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("account-test", 0))

    def replies():
        return [token(), reply("fetch_balance"), reply("fetch_positions")]

    https.side_effect = replies()
    with BrokerEngine(environment="paper") as engine:
        engine.add_broker("kiwoom", **options())
        expected = engine.fetch_balance("kiwoom"), engine.fetch_positions("kiwoom")

    async def run():
        async with AsyncBrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", **options())
            return await engine.fetch_balance("kiwoom"), await engine.fetch_positions("kiwoom")

    https.side_effect = replies()
    assert asyncio.run(run()) == expected
    assert type(expected[0]) is Balance and type(expected[1][0]) is Position
    assert https.call_count == 6
