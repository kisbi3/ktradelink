"""Toss listings, supplied entirely through synthetic HTTPS doubles."""

from dataclasses import FrozenInstanceError, replace

import pytest

import ktradelink as kt
from ktradelink._markets import plan_markets
from ktradelink.models import Market
from tests.test_public_db_toss import TOSS_TOKEN
from tests.test_public_fetch_ticker import Clock, assert_clean, body, client, connection, serve

ROW = dict(symbol="0101N0", name="가상", isinCode="KR0000000000", securityType="ETF",
           isCommonShare=False)


def response(*rows):
    return connection(data=body({"result": list(rows)}))


def token():
    return connection(data=body(TOSS_TOKEN))


def test_market_value_is_typed_and_immutable():
    m = Market("toss", "KOSPI", "0101N0", "가상", "ETF", False, "KR0000000000")
    assert not hasattr(m, "__dict__")
    with pytest.raises(FrozenInstanceError):
        m.symbol = "005930"
    for invalid in (dict(isin=""), dict(symbol="00593a"), dict(name="  "),
                    dict(security_type="?"), dict(is_common_share=1)):
        with pytest.raises(ValueError):
            replace(m, **invalid)


def test_capabilities_and_disabled_gates(monkeypatch):
    factory = serve(monkeypatch)
    for broker in ("kis", "ls", "kiwoom", "db", "meritz", "toss"):
        rows = [c for c in kt.capabilities(broker) if c.method == "load_markets"]
        assert [c.state for c in rows] == [
            "documented_candidate" if broker in ("toss", "kiwoom") else "unsupported",
            "documented_candidate" if broker == "kiwoom" else "unsupported",
        ]
    with pytest.raises(kt.UnsupportedCapability):
        client("ls").load_markets(market="KOSPI")
    with pytest.raises(kt.NetworkDisabled):
        client("toss", allow_network=False).load_markets(market="KOSDAQ")
    c = client("toss")
    for args in (dict(market="kr"), dict(market="KOSPI", reload=1), dict(market=None)):
        with pytest.raises(kt.InvalidParameter):
            c.load_markets(**args)
    monkeypatch.setattr("ktradelink._public_client.markets_ready", lambda _: False)
    with pytest.raises(kt.UnsupportedCapability):
        c.load_markets(market="KOSPI")
    factory.assert_not_called()


def test_snapshot_cache_by_board_invalidation_and_close(monkeypatch):
    pytest.importorskip("_ktradelink_native")
    ticks = Clock(0)
    monkeypatch.setattr("ktradelink._public_client.monotonic_ns", ticks)
    listing = response(ROW)
    factory = serve(monkeypatch, token(), listing, response(), response(ROW, ROW),
                    response(dict(ROW, name="신규")), response())
    c = client("toss")
    initial = c.load_markets(market="KOSPI")
    assert initial == (Market("toss", "KOSPI", "0101N0", "가상", "ETF", False, "KR0000000000"),)
    assert listing.request.call_args.args == ("GET", "/api/v1/stocks/all?market=KOSPI&status=ACTIVE")
    assert listing.request.call_args.kwargs["body"] is None
    assert c.load_markets(market="KOSDAQ") == ()
    assert c.load_markets(market="KOSPI") is initial
    assert factory.call_count == 3
    with pytest.raises(kt.ResponseSchemaError) as error:
        c.load_markets(market="KOSPI", reload=True)
    assert_clean(error.value)
    assert c.load_markets(market="KOSPI") is initial
    assert c.load_markets(market="KOSPI", reload=True)[0].name == "신규"
    ticks.now = 86_400_000_000_000
    assert c.load_markets(market="KOSPI") == ()
    assert factory.call_count == 6
    c.close()
    assert not c._market_cache
    with pytest.raises(kt.ClientClosed):
        c.load_markets(market="KOSPI")


@pytest.mark.parametrize("rows", [
    [dict(ROW, symbol="005930_NX")], [dict(ROW, isinCode="malformed")],
    [dict(ROW, isCommonShare=1)], [dict(ROW, name=None)], [dict(ROW, securityType="UNKNOWN")],
    [ROW, dict(ROW, symbol="005930")],
])
def test_invalid_row_rejects_whole_response(monkeypatch, rows):
    pytest.importorskip("_ktradelink_native")
    serve(monkeypatch, token(), response(*rows))
    c = client("toss")
    with pytest.raises(kt.ResponseSchemaError) as error:
        c.load_markets(market="KOSDAQ")
    assert_clean(error.value)
    assert not c._market_cache


def test_pacing_groups_cache_hit_and_canonical_plan(monkeypatch):
    pytest.importorskip("_ktradelink_native")
    monkeypatch.setattr("ktradelink._pacing.monotonic_ns", lambda: 0)
    factory = serve(monkeypatch, token(), response(ROW))
    c = client("toss", rate_limit=True)
    first = c.load_markets(market="KOSPI")
    assert c.load_markets(market="KOSPI") is first
    with pytest.raises(kt.RateLimitExceeded):
        c.load_markets(market="KOSDAQ")
    assert c._transport._pacer.allows("toss", "live", "quote", "/api/v1/prices")
    assert factory.call_count == 2
    plan = plan_markets("toss", "live", "KOSPI")
    with pytest.raises(kt.TransportError) as caught:
        c._fetch_quote(replace(plan, path="/unexpected"))
    assert caught.value.delivery is kt.DeliveryState.NOT_SENT
    assert factory.call_count == 2
