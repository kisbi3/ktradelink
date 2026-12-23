"""ADR 0054. Price and order book of each Korean market. Synthetic values, every connection is a mock."""

import json
from dataclasses import replace

import pytest

import ktradelink as kt
from ktradelink._order_book_plan import plan_order_book_request
from ktradelink._request_plan import QuotePlanUnavailable, plan_ticker_request
from tests import test_kiwoom_bundle as kiwoom
from tests import test_meritz_client as meritz
from tests.test_public_fetch_ohlcv import token
from tests.test_public_fetch_order_book import payload
from tests.test_public_fetch_ticker import QUOTE_BODIES, body, connection, serve

CODE = "005930"
SCOPE = "KRX and NXT combined by the broker"
MARKETS = {"KRX": ("", "J", None), "NXT": ("_NX", "NJ", None), "BROKER_COMPOSITE": ("_AL", "TJ", SCOPE)}
CALLS = {"fetch_ticker": ("ka10001", "/api/dostk/stkinfo", "/market/v1/prices"),
         "fetch_order_book": ("ka10004", "/api/dostk/mrkcond", "/market/v1/orderbook")}
https = kiwoom.https
cases = pytest.mark.parametrize("venue", MARKETS)
calls = pytest.mark.parametrize("call", CALLS)


def kiwoom_read(https, call, venue, **change):
    data = QUOTE_BODIES["kiwoom"] | {"stk_cd": CODE + MARKETS[venue][0]} if call == "fetch_ticker" else payload("kiwoom")
    https.side_effect = [token(), conn := kiwoom.reply({**data, **change}, CALLS[call][0])]
    return conn, lambda: getattr(kiwoom.client(), call)(CODE, venue=venue)


def meritz_read(monkeypatch, call, venue, **change):
    data = meritz.QUOTE if call == "fetch_ticker" else meritz.book_payload()
    data = {**data, "data": data["data"] | change}
    conn = connection(data=body(data))
    serve(monkeypatch, connection(data=body(meritz.TOKEN)), conn)
    return conn, lambda: getattr(meritz.client(), call)(CODE, venue=venue)


@cases
@calls
def test_kiwoom_names_the_market_in_the_code(call, venue, https):
    pytest.importorskip("_ktradelink_native")
    conn, read = kiwoom_read(https, call, "KRX")
    krx = read()
    conn, read = kiwoom_read(https, call, venue)
    found = read()
    api_id, path, _ = CALLS[call]
    assert kiwoom.sent(conn) == (("POST", path), api_id, {"stk_cd": CODE + MARKETS[venue][0]})
    # The same fields and values, under the market that was asked for.
    assert found == replace(krx, venue=venue, scope_description=MARKETS[venue][2])
    assert (found.symbol, found.venue, found.currency) == (CODE, venue, "KRW")


@cases
@calls
def test_meritz_names_the_market_in_a_parameter(call, venue, monkeypatch):
    pytest.importorskip("_ktradelink_native")
    krx = meritz_read(monkeypatch, call, "KRX")[1]()
    conn, read = meritz_read(monkeypatch, call, venue)
    found = read()
    assert conn.request.call_args.args == (
        "GET", f"{CALLS[call][2]}?mrkt_div_code={MARKETS[venue][1]}&iscd={CODE}")
    scope = MARKETS[venue][2]
    if scope and call == "fetch_order_book":  # Its sizes were those of KRX alone.
        scope = "requested as KRX and NXT combined; the depth may be that of KRX only, NXT inclusion is unverified"
    assert found == replace(krx, venue=venue, scope_description=scope)


@cases
@calls
def test_a_meritz_quote_that_names_another_market_is_refused(call, venue, monkeypatch):
    pytest.importorskip("_ktradelink_native")
    for _, market, _ in MARKETS.values():  # The field is documented for the request only.
        _, read = meritz_read(monkeypatch, call, venue, mrkt_div_code=market)
        if market == MARKETS[venue][1]:
            assert read().venue == venue
        else:
            with pytest.raises(kt.ResponseSchemaError) as caught:
                read()
            assert caught.value.detail == "mrkt_div_code: VenueMismatch"


@pytest.mark.parametrize("venue,echo", [
    ("NXT", CODE), ("NXT", CODE + "_AL"), ("BROKER_COMPOSITE", CODE), ("BROKER_COMPOSITE", "005935_AL"),
    ("KRX", CODE + "_NX")])
def test_a_kiwoom_price_of_another_market_is_refused(venue, echo, https):
    pytest.importorskip("_ktradelink_native")
    _, read = kiwoom_read(https, "fetch_ticker", venue, stk_cd=echo)
    assert kiwoom.failure(read).delivery is kt.DeliveryState.RESPONSE_RECEIVED


@calls
def test_a_meritz_quote_of_another_share_is_refused(call, monkeypatch):
    pytest.importorskip("_ktradelink_native")
    _, read = meritz_read(monkeypatch, call, "NXT", shrn_iscd="005935")
    with pytest.raises(kt.ResponseSchemaError):
        read()


@calls
@pytest.mark.parametrize("venue,error", [("SOR", kt.InvalidVenue), ("nxt", kt.InvalidVenue), (None, kt.InvalidVenue)])
def test_unknown_markets_send_nothing(call, venue, error, https):
    for make in (kiwoom.client, meritz.client):
        with pytest.raises(error):
            getattr(make(), call)(CODE, venue=venue)
    https.assert_not_called()


@pytest.mark.parametrize("venue", ["NXT", "BROKER_COMPOSITE"])
def test_plans_exist_for_two_brokers_only(venue):
    for plan in (plan_ticker_request, plan_order_book_request):
        assert json.loads(plan("kiwoom", CODE, venue=venue, environment="live").json_body) == {
            "stk_cd": CODE + MARKETS[venue][0]}
        assert plan("meritz", CODE, venue=venue, environment="live").query[0] == ("mrkt_div_code", MARKETS[venue][1])
        for broker in ("kis", "db"):
            with pytest.raises(QuotePlanUnavailable, match="Venue"):
                plan(broker, CODE, venue=venue, environment="live")
