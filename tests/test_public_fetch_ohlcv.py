"""ADR 0022. No accounts. Every connection, including 'live', is a mock."""

import http.client
import json
import ssl
from dataclasses import replace
from datetime import timedelta, timezone
from unittest.mock import MagicMock

import pytest

import ktradelink as kt
from ktradelink import _native, _public_client
from ktradelink.models import Candle
from ktradelink.models.candle import _session_anchor

KEY, SECRET, TOKEN, MESSAGE = ("SYNTHETIC_" + name for name in ("KEY", "SECRET", "TOKEN", "TEXT"))
MON = _session_anchor("2026-11-02")
TUE = _session_anchor("2026-11-03")
WED = _session_anchor("2026-11-04")
QUERY = dict(symbol="005930", since=MON, until=WED, adjustment="adjusted")


def client(broker="kiwoom", environment="paper", enabled=True):
    return kt.connect(
        broker, environment=environment, credentials=kt.Credentials(KEY, SECRET),
        allow_network=enabled, accept_unverified=enabled,
        kis_expiry_timezone=timezone(timedelta(hours=9)) if broker == "kis" else None,
        db_production_key_acknowledged=broker == "db",
        db_no_prior_token_acknowledged=broker == "db",
    )


def row(day):
    return dict(dt=day, open_pric="11", high_pric="12", low_pric="10", cur_prc="11.00001",
                trde_qty="0")


def page(*days):
    return dict(return_code=0, stk_cd="005930", result_list=list(map(row, days)))


def connection(data, status=200, api_id="ka11081", *, flag="Y", key=MESSAGE):
    conn = MagicMock()
    response = conn.getresponse.return_value
    response.status, response.length = status, None
    response.read.return_value = data if type(data) is bytes else json.dumps(data).encode()
    headers = {"api-id": api_id, "cont-yn": flag, "next-key": key}
    response.getheader.side_effect = headers.get
    return conn


def token():
    return connection({"token": TOKEN, "token_type": "Bearer", "return_code": 0,
                       "expires_dt": "20270102120103"}, api_id="au10001")


@pytest.fixture(autouse=True)
def https(monkeypatch):
    factory = MagicMock(side_effect=AssertionError("unexpected HTTPS connection"))
    monkeypatch.setattr(http.client, "HTTPSConnection", factory)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: 1798815600000)
    return factory


@pytest.fixture
def native():
    pytest.importorskip("_ktradelink_native")


def test_discovery_keeps_every_other_broker_blocked(https):
    for broker in ("kis", "kiwoom", "ls", "db", "toss", "meritz"):
        rows = [r for r in kt.capabilities(broker) if r.method == "fetch_ohlcv"]
        ready = {"kiwoom": ("live", "paper"), "meritz": ("live",)}.get(broker, ())
        assert [(r.venue, r.environment, r.state) for r in rows] == [
            ("KRX", env, "documented_candidate" if env in ready else "unsupported")
            for env in ("live", "paper")
        ]
        if broker != "kiwoom":
            with pytest.raises(kt.UnsupportedCapability):
                client(broker, "live", enabled=False).fetch_ohlcv(**QUERY)
    https.assert_not_called()


@pytest.mark.parametrize(("change", "error"), [
    ({"symbol": "005930_NX"}, kt.InvalidSymbol), ({"symbol": "0101n0"}, kt.InvalidSymbol),
    ({"venue": "NXT"}, kt.UnsupportedCapability), ({"venue": "krx"}, kt.InvalidVenue),
    ({"venue": "BROKER_COMPOSITE"}, kt.UnsupportedCapability),
    ({"timeframe": "1m"}, kt.UnsupportedCapability), ({"session": "all"}, kt.UnsupportedCapability),
    ({"adjustment": "raw"}, kt.UnsupportedCapability), ({"adjustment": None}, kt.InvalidParameter),
    ({"since": None}, kt.InvalidParameter), ({"until": None}, kt.InvalidParameter),
    ({"since": None, "until": None, "limit": 1}, kt.InvalidParameter),
    ({"since": MON / 1.0}, kt.InvalidParameter), ({"since": -1}, kt.InvalidParameter),
    ({"until": 10**100}, kt.InvalidParameter), ({"since": WED}, kt.InvalidParameter),
    ({"since": True}, kt.InvalidParameter), ({"until": WED + 0.5}, kt.InvalidParameter),
    ({"limit": 0}, kt.InvalidParameter), ({"limit": False}, kt.InvalidParameter),
    ({"limit": 1.0}, kt.InvalidParameter), ({"params": {"base_dt": MESSAGE}}, kt.InvalidParameter),
])
def test_rejections_precede_preflight_and_token(change, error, https, monkeypatch):
    probe = MagicMock()
    monkeypatch.setattr(_public_client, "_daily_decoder_preflight", probe)
    with pytest.raises(error) as caught:
        client().fetch_ohlcv(**(QUERY | change))
    assert caught.value.delivery is kt.DeliveryState.NOT_SENT
    assert caught.value.__context__ is caught.value.__cause__ is None
    assert MESSAGE not in str(caught.value)
    probe.assert_not_called()
    https.assert_not_called()


def test_no_implicit_adjustment_network_or_label(https):
    c = client(enabled=False)
    with pytest.raises(TypeError):
        c.fetch_ohlcv("005930", "1d", MON, until=WED)
    with pytest.raises(kt.NetworkDisabled):
        c.fetch_ohlcv(**QUERY)
    window = QUERY | {"since": MON + 1, "until": TUE}
    assert c.fetch_ohlcv(**window) == ()
    assert client().fetch_ohlcv(**window) == ()
    c.close()
    with pytest.raises(kt.ClientClosed):
        c.fetch_ohlcv(**window)
    https.assert_not_called()


@pytest.mark.parametrize("enabled", [False, True])
def test_inherited_client_refuses_even_a_closed_market_window(https, monkeypatch, enabled):
    session = client(enabled=enabled)
    window = QUERY | {"since": _session_anchor("2026-10-31"), "until": MON}
    assert session.fetch_ohlcv(**window) == ()
    provider = session._provider
    session._state_lock = None
    monkeypatch.setattr(_public_client, "getpid", lambda: -1)
    assert session.closed
    with pytest.raises(kt.ClientClosed, match="client_inherited_from_another_process") as caught:
        session.fetch_ohlcv(**window)
    assert caught.value.delivery is kt.DeliveryState.NOT_SENT
    assert session._provider is not provider
    https.assert_not_called()


@pytest.mark.parametrize("index", [0, 1])
def test_daily_volume_is_returned_as_received(index, https, native):
    data = page("20261102", "20261103")
    data["result_list"][index]["trde_qty"] = "4294967295"
    https.side_effect = [token(), connection(data)]
    bars = client().fetch_ohlcv(**QUERY)
    assert [bar.volume == 4294967295 for bar in bars] == [index == 0, index == 1]
    assert https.call_count == 2


def test_older_volume_outside_the_range_does_not_block_recent_bars(https, native):
    data = page("20261030", "20261102", "20261103")
    data["result_list"][0]["trde_qty"] = "4294967295"
    https.side_effect = [token(), connection(data)]
    bars = client().fetch_ohlcv(**QUERY)
    assert [bar.volume for bar in bars] == [0, 0]
    assert https.call_count == 2


@pytest.mark.parametrize("mode", ["rejects", "drops"])
def test_legacy_daily_volume_stops_before_send(mode, https, native, monkeypatch):
    decode = _native.decode_kiwoom_regular_daily_candidate

    def legacy(symbol, venue, adjustment, payload):
        bars = decode(symbol, venue, adjustment, payload)
        if "4294967295" not in payload:
            return bars
        if mode == "rejects":
            raise ValueError("trde_qty: SaturatedVolume")
        return tuple(replace(bar, volume=None) for bar in bars)

    monkeypatch.setattr(_native, "decode_kiwoom_regular_daily_candidate", legacy)
    with pytest.raises(kt.UnsupportedCapability, match="native_decoder_unavailable"):
        client().fetch_ohlcv(**QUERY)
    https.assert_not_called()


@pytest.mark.parametrize("mode", ["missing", "wrong_type", "ignores_symbol", "loses_precision"])
def test_unusable_native_seam_fails_before_any_send(mode, https, monkeypatch):
    from decimal import Decimal

    def broken(*args):
        if mode == "missing":
            raise RuntimeError(MESSAGE)
        if mode == "wrong_type":
            return {}
        price = "11.01" if mode == "loses_precision" else "11.0100"
        return (Candle("005930", "KRX", "kiwoom", "1d", MON, "2026-11-02",
                       Decimal(10), Decimal(12), Decimal(9), Decimal(price),
                       0, "adjusted", "regular"),)

    monkeypatch.setattr(_native, "decode_kiwoom_regular_daily_candidate", broken)
    with pytest.raises(kt.UnsupportedCapability) as caught:
        client().fetch_ohlcv(**QUERY)
    assert caught.value.reason == "native_decoder_unavailable"
    assert caught.value.__context__ is None
    https.assert_not_called()


@pytest.mark.parametrize(("env", "host"), [("live", "api.kiwoom.com"), ("paper", "mockapi.kiwoom.com")])
@pytest.mark.parametrize("limit", [None, 1, 2, 3])
def test_bound_wire_and_native_page(env, host, limit, https, native, caplog):
    quote = connection(page("20261103", "20261030", "20261102"))
    https.side_effect = [token(), quote]
    bars = client(environment=env).fetch_ohlcv("005930", "1d", MON, limit, until=WED,
                                               adjustment="adjusted", params={})
    assert type(bars) is tuple and all(type(b) is Candle for b in bars)
    assert [b.timestamp for b in bars] == [MON, TUE][:limit]
    assert bars[0].volume == 0 and str(bars[0].close) == "11.00001"
    assert bars[0].complete is bars[0].retrieved_at is bars[0].source_timestamp is None
    assert (bars[0].venue, bars[0].symbol, bars[0].broker) == ("KRX", "005930", "kiwoom")
    assert (bars[0].session, bars[0].timeframe, bars[0].adjustment) == ("regular", "1d", "adjusted")
    assert https.call_count == 2
    for call in https.call_args_list:
        assert call.args[0] == host and call.kwargs["context"].verify_mode == ssl.CERT_REQUIRED
    send = quote.request.call_args
    assert send.args == ("POST", "/api/dostk/chart")
    assert send.kwargs["headers"] == {
        "api-id": "ka11081", "authorization": f"Bearer {TOKEN}",
        "content-type": "application/json;charset=UTF-8", "cont-yn": "N", "next-key": "",
    }
    assert json.loads(send.kwargs["body"]) == {
        "stk_cd": "005930", "base_dt": "20261103", "upd_stkpc_tp": "1",
    }
    for secret in (KEY, SECRET, TOKEN, MESSAGE):
        assert secret not in repr(bars) + caplog.text


@pytest.mark.parametrize("header", [None, "ka10081", "ka11081, ka11081", MESSAGE])
def test_api_header_is_required_before_decoding(header, https, native):
    https.side_effect = [token(), connection(page("20261102", "20261103"), api_id=header)]
    with pytest.raises(kt.ResponseSchemaError) as caught:
        client().fetch_ohlcv(**QUERY)
    assert caught.value.reason == "daily_api_id_mismatch"
    assert MESSAGE not in str(caught.value)
    assert https.call_count == 2


@pytest.mark.parametrize(("data", "error"), [
    (page(), kt.IncompleteMarketData),
    (page("20261103"), kt.IncompleteMarketData),
    (page("20261030", "20261103"), kt.IncompleteMarketData),
    (page("20261102", "20261104"), kt.ResponseSchemaError),
    (page("20261102", "20261102"), kt.ResponseSchemaError),
    (page("20261102", "20260229"), kt.ResponseSchemaError),
    (page("20261102") | {"stk_cd": MESSAGE}, kt.ResponseSchemaError),
    (page("20261102") | {"stk_dt_pole_chart_qry": []}, kt.ResponseSchemaError),
    (page("20261102") | {"result_list": [row("20261102"), row("20261030") |
                                         {"cur_prc": "-123"}]}, kt.ResponseSchemaError),
    ({"return_code": True}, kt.ResponseSchemaError),
    ({"return_code": "0"}, kt.ResponseSchemaError),
    (b'{"return_code":1,"return_code":0}', kt.ResponseSchemaError),
    (b"\xff", kt.ResponseSchemaError),
    ({"return_code": 1700, "return_msg": MESSAGE}, kt.RateLimitExceeded),
    ({"return_code": 8104}, kt.UnsupportedCapability),
    ({"return_code": 999999, "return_msg": MESSAGE}, kt.BrokerRejected),
])
def test_reject_whole_response_without_retry_or_leak(data, error, https, native):
    https.side_effect = [token(), connection(data)]
    with pytest.raises(error) as caught:
        client().fetch_ohlcv(**QUERY, limit=1)
    exc = caught.value
    assert exc.stage == "quote" and exc.delivery is kt.DeliveryState.RESPONSE_RECEIVED
    assert exc.__cause__ is exc.__context__ is None
    for secret in (KEY, SECRET, TOKEN, MESSAGE):
        assert secret not in str(exc) + repr(exc) + str(vars(exc))
    assert https.call_count == 2


def test_missing_last_label_needs_full_coverage_without_limit(https, native):
    https.side_effect = [token(), connection(page("20261102"))]
    with pytest.raises(kt.IncompleteMarketData):
        client().fetch_ohlcv(**QUERY)
    assert https.call_count == 2


@pytest.mark.parametrize("rejection", [
    {"return_code": 8005}, {"return_code": 3, "return_msg": f"[8005:{MESSAGE}]"},
])
def test_daily_foreign_symbol_cannot_revoke_token(https, native, rejection):
    https.side_effect = [token(), connection({**rejection, "stk_cd": "000660"}),
                         connection(page("20261102", "20261103"))]
    c = client()
    with pytest.raises(kt.ResponseSchemaError) as caught:
        c.fetch_ohlcv(**QUERY)
    assert caught.value.reason == "quote_symbol_unverified"
    assert caught.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
    assert MESSAGE not in repr(vars(caught.value))
    assert https.call_count == 2 and c._reusable_token()
    assert len(c.fetch_ohlcv(**QUERY)) == 2
    assert https.call_count == 3


@pytest.mark.parametrize("error", [
    {"return_code": 8005}, {"return_code": 3, "return_msg": "[8005:SYNTHETIC]"},
])
def test_daily_auth_rejection_drops_token_but_never_replays(https, native, error):
    https.side_effect = [token(), connection(error), token(),
                         connection(page("20261102", "20261103"))]
    c = client()
    with pytest.raises(kt.AuthenticationError):
        c.fetch_ohlcv(**QUERY)
    assert https.call_count == 2
    assert len(c.fetch_ohlcv(**QUERY)) == 2
    assert https.call_count == 4


def test_cached_token_does_not_skip_daily_preflight(https, native, monkeypatch):
    ticker = connection({"return_code": 0, "stk_cd": "005930", "cur_prc": "10"}, api_id="ka10001")
    quote = connection(page("20261103", "20261102"))
    https.side_effect = [token(), ticker, quote, quote]
    probe = MagicMock(wraps=_public_client._daily_decoder_preflight)
    monkeypatch.setattr(_public_client, "_daily_decoder_preflight", probe)
    c = client()
    c.fetch_ticker("005930")
    probe.assert_not_called()
    assert c.fetch_ohlcv(**QUERY) == c.fetch_ohlcv(**QUERY)
    probe.assert_called_once_with()
    assert https.call_count == 4


def test_closed_window_needs_neither_extension_nor_token(https, monkeypatch):
    probe = MagicMock()
    monkeypatch.setattr(_public_client, "_daily_decoder_preflight", probe)
    args = QUERY | {"since": _session_anchor("2025-10-03"), "until": _session_anchor("2025-10-10")}
    assert client().fetch_ohlcv(**args) == ()
    assert client(enabled=False).fetch_ohlcv(**args) == ()
    with pytest.raises(kt.InvalidParameter):
        client().fetch_ohlcv(**args, limit=0)
    with pytest.raises(kt.UnsupportedCapability):
        client().fetch_ohlcv(**(args | {"adjustment": "raw"}))
    probe.assert_not_called()
    https.assert_not_called()


def test_friday_to_monday_and_limit_use_sessions_not_elapsed_days(https, native):
    quote = connection(page("20261103", "20261102", "20261030"))
    https.side_effect = [token(), quote]
    bars = client().fetch_ohlcv(**(QUERY | {"since": _session_anchor("2026-10-30"), "limit": 2}))
    assert [b.session_date for b in bars] == ["2026-10-30", "2026-11-02"]
    assert json.loads(quote.request.call_args.kwargs["body"])["base_dt"] == "20261103"
    assert https.call_count == 2


def test_public_rejects_unexpected_weekend_even_if_not_needed(https, native):
    https.side_effect = [token(), connection(page("20261102", "20261101"))]
    with pytest.raises(kt.ResponseSchemaError, match="daily_bar_on_closure"):
        client().fetch_ohlcv(**QUERY, limit=1)
    assert https.call_count == 2


@pytest.mark.parametrize(("flag", "key", "reason"), [
    ("Y", MESSAGE, "daily_more_pages_indicated"),
    ("N", "", "daily_coverage_unproven"),
    (None, None, "daily_coverage_unproven"),
])
def test_incomplete_response_distinguishes_a_hint_without_following_it(
    flag, key, reason, https, native,
):
    https.side_effect = [token(), connection(page("20261103"), flag=flag, key=key)]
    with pytest.raises(kt.IncompleteMarketData) as caught:
        client().fetch_ohlcv(**QUERY, limit=1)
    assert caught.value.reason == reason
    assert MESSAGE not in str(vars(caught.value))
    assert https.call_count == 2


@pytest.mark.parametrize(("flag", "key"), [(None, None), ("N", ""), ("Y", MESSAGE)])
def test_coverage_proof_is_independent_of_continuation(flag, key, https, native):
    https.side_effect = [token(), connection(page("20261102"), flag=flag, key=key)]
    assert client().fetch_ohlcv(**QUERY, limit=1)[0].timestamp == MON
    assert https.call_count == 2


@pytest.mark.parametrize(("flag", "key"), [("Y", ""), ("N", MESSAGE), ("Y, Y", MESSAGE)])
def test_invalid_continuation_never_leaks_or_sends_again(flag, key, https, native):
    https.side_effect = [token(), connection(page("20261102", "20261103"), flag=flag, key=key)]
    with pytest.raises(kt.ResponseSchemaError) as caught:
        client().fetch_ohlcv(**QUERY)
    assert caught.value.reason == "daily_continuation_invalid"
    assert caught.value.__context__ is None and MESSAGE not in repr(caught.value)
    assert https.call_count == 2


def test_mapped_auth_failure_precedes_bad_continuation(https, native):
    https.side_effect = [token(), connection({"return_code": 8005}, flag="Y", key=None)]
    with pytest.raises(kt.AuthenticationError):
        client().fetch_ohlcv(**QUERY)
    assert https.call_count == 2


def test_calendar_rollover_skips_only_documented_closures():
    with client(enabled=False) as offline:
        start = _session_anchor("2026-12-31")
        end = _session_anchor("2027-01-04")
        assert offline.fetch_ohlcv("005930", since=start, until=end, adjustment="adjusted") == ()
        with pytest.raises(kt.NetworkDisabled):
            offline.fetch_ohlcv("005930", since=start, until=end + 1, adjustment="adjusted")
