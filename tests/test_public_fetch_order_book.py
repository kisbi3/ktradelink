"""ADR 0021. Only synthetic fixtures and mocked HTTPS, including 'live' plans."""

import http.client
import json
import ssl
from dataclasses import replace
from datetime import timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import ktradelink as kt
from ktradelink import _native, _public_client
from ktradelink.models import OrderBook, OrderBookLevel

BOOKS = Path(__file__).parent / "fixtures" / "order_book"
FILES = {"kis": "kis-fhkst01010200-synthetic.json", "kiwoom": "kiwoom-ka10004-synthetic.json"}
HOSTS = {
    ("kis", "live"): ("openapi.koreainvestment.com", 9443),
    ("kis", "paper"): ("openapivts.koreainvestment.com", 29443),
    ("kiwoom", "live"): ("api.kiwoom.com", None),
    ("kiwoom", "paper"): ("mockapi.kiwoom.com", None),
}
KEY, SECRET, TOKEN, MESSAGE = ("SYNTHETIC_" + name for name in ("KEY", "SECRET", "TOKEN", "TEXT"))


def client(broker, environment="live", *, enabled=True):
    return kt.connect(
        broker, environment=environment, credentials=kt.Credentials(KEY, SECRET),
        allow_network=enabled, accept_unverified=enabled,
        kis_expiry_timezone=timezone(timedelta(hours=9)) if broker == "kis" else None,
        db_production_key_acknowledged=broker == "db",
        db_no_prior_token_acknowledged=broker == "db",
    )


def payload(broker):
    return json.loads((BOOKS / FILES[broker]).read_bytes())


def connection(data, status=200):
    conn = MagicMock()
    response = conn.getresponse.return_value
    response.status, response.length = status, None
    api = "ka10001" if type(data) is dict and "cur_prc" in data else "ka10004"
    response.getheader.side_effect = {"api-id": api}.get
    response.read.return_value = data if type(data) is bytes else json.dumps(data).encode()
    return conn


def token(broker):
    if broker == "kis":
        return connection({"access_token": TOKEN, "token_type": "Bearer",
                           "access_token_token_expired": "2027-01-02 12:01:03"})
    return connection({"token": TOKEN, "token_type": "Bearer", "return_code": 0,
                       "expires_dt": "20270102120103"})


@pytest.fixture(autouse=True)
def https(monkeypatch):
    factory = MagicMock(side_effect=AssertionError("unexpected HTTPS connection"))
    monkeypatch.setattr(http.client, "HTTPSConnection", factory)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: 1798815600000)
    return factory


@pytest.fixture
def native():
    pytest.importorskip("_ktradelink_native")


def test_capabilities_by_method_and_environment():
    for broker in ("kis", "kiwoom", "ls", "db", "toss", "meritz"):
        rows = kt.capabilities(broker)
        assert [(c.method, c.environment) for c in rows] == [
            ("fetch_ticker", "live"), ("fetch_ticker", "paper"),
            ("fetch_order_book", "live"), ("fetch_order_book", "paper"),
            ("fetch_ohlcv", "live"), ("fetch_ohlcv", "paper"),
            *((method, environment) for method in (
                "fetch_minute_ohlcv", "fetch_tick_ohlcv", "fetch_trades", "load_markets",
                "fetch_balance", "fetch_positions",
                "fetch_open_orders", "fetch_fills", "create_order", "amend_order", "cancel_order",
            ) for environment in ("live", "paper")),
        ]
        for row in rows[2:4]:
            assert (row.broker, row.venue) == (
                broker, "BROKER_COMPOSITE" if broker == "toss" else "KRX"
            )
            assert row.state == ("documented_candidate" if broker in FILES or (
                broker in ("db", "toss", "meritz") and row.environment == "live"
            ) else "unsupported")
        assert client(broker, enabled=False).capabilities == rows[::2]


@pytest.mark.parametrize("broker", ["ls", "toss"])
def test_no_krx_book_for_other_brokers(broker, https):
    with pytest.raises(kt.UnsupportedCapability) as caught:
        client(broker).fetch_order_book("005930")
    assert caught.value.delivery is kt.DeliveryState.NOT_SENT
    https.assert_not_called()


@pytest.mark.parametrize("limit", [False, True, 0, -1, 11, 2**80, 1.0, "2", [], Decimal(2)])
def test_invalid_limits_never_reach_preflight(limit, https, monkeypatch):
    probe = MagicMock()
    monkeypatch.setattr(_public_client, "_book_decoder_preflight", probe)
    with pytest.raises(kt.InvalidParameter) as caught:
        client("kis").fetch_order_book("005930", limit=limit)
    assert caught.value.delivery is kt.DeliveryState.NOT_SENT
    probe.assert_not_called()
    https.assert_not_called()


@pytest.mark.parametrize(("symbol", "kwargs", "error"), [
    ("005930_NX", {}, kt.InvalidSymbol), ("0101n0", {}, kt.InvalidSymbol),
    ("005930", {"venue": "NXT"}, kt.UnsupportedCapability),
    ("005930", {"venue": "BROKER_COMPOSITE"}, kt.UnsupportedCapability),
    ("005930", {"venue": None}, kt.InvalidVenue),
    ("005930", {"params": {"limit": 1}}, kt.InvalidParameter),
    ("005930", {"params": []}, kt.InvalidParameter),
])
def test_arguments_precede_network_gate(symbol, kwargs, error, https):
    with pytest.raises(error) as caught:
        client("kiwoom", enabled=False).fetch_order_book(symbol, **kwargs)
    assert caught.value.delivery is kt.DeliveryState.NOT_SENT
    https.assert_not_called()


def test_disabled_and_closed_clients_stop_before_native_or_token(monkeypatch, https):
    probe = MagicMock()
    monkeypatch.setattr(_public_client, "_book_decoder_preflight", probe)
    disabled = kt.connect("kiwoom", environment="paper", credentials=kt.Credentials(KEY, SECRET))
    with pytest.raises(kt.NetworkDisabled):
        disabled.fetch_order_book("005930")
    disabled.close()
    with pytest.raises(kt.ClientClosed):
        disabled.fetch_order_book("005930")
    probe.assert_not_called()
    https.assert_not_called()


@pytest.mark.parametrize("failure", ["absent", "wrong_symbol", "ignores_invalid_tail"])
def test_bad_native_build_stops_before_token(failure, monkeypatch, https):
    def broken(broker, symbol, venue, text, *, limit):
        if failure == "absent":
            raise _native.NativeCoreUnavailable(MESSAGE)
        return OrderBook(
            symbol="000660" if failure == "wrong_symbol" else symbol, venue=venue, broker=broker,
            bids=(OrderBookLevel(Decimal(99), 0), OrderBookLevel(Decimal(98), 1)),
            asks=(OrderBookLevel(Decimal(101), 1), OrderBookLevel(Decimal(102), 2)),
        )

    monkeypatch.setattr(_native, "decode_order_book_candidate", broken)
    with pytest.raises(kt.UnsupportedCapability) as caught:
        client("kis").fetch_order_book("005930")
    assert caught.value.reason == "native_decoder_unavailable"
    assert caught.value.delivery is kt.DeliveryState.NOT_SENT
    assert caught.value.__context__ is None
    https.assert_not_called()


@pytest.mark.parametrize(("broker", "env"), HOSTS)
@pytest.mark.parametrize("limit", [None, 1, 3, 10])
def test_real_decoder_and_mocked_wire(broker, env, limit, https, native, caplog):
    symbol = "0101N0" if broker == "kis" else "005930"
    auth, quote = token(broker), connection(payload(broker))
    https.side_effect = [auth, quote]
    book = client(broker, env).fetch_order_book(symbol, limit=limit, params={})
    assert type(book) is OrderBook
    assert (book.broker, book.symbol, book.venue) == (broker, symbol, "KRX")
    assert len(book.bids) == len(book.asks) == (limit or 10)
    assert book.bids[0] == OrderBookLevel(Decimal("70000"), 12)
    assert book.asks[0] == OrderBookLevel(Decimal("70100"), 9)
    if limit != 1:
        assert book.bids[1].quantity == book.asks[2].quantity == 0
    assert book.timestamp is book.retrieved_at is None and book.info == {}
    assert https.call_count == 2
    for call in https.call_args_list:
        assert (call.args[0], call.kwargs["port"]) == HOSTS[broker, env]
        assert call.kwargs["context"].verify_mode == ssl.CERT_REQUIRED
    assert auth.request.call_count == quote.request.call_count == 1
    call = quote.request.call_args
    headers = call.kwargs["headers"]
    assert headers["authorization"] == f"Bearer {TOKEN}"
    if broker == "kis":
        assert call.args == ("GET", "/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn"
                             "?FID_COND_MRKT_DIV_CODE=J&FID_INPUT_ISCD=0101N0")
        assert (headers["tr_id"], headers["custtype"], headers["tr_cont"]) == (
            "FHKST01010200", "P", "")
        assert (headers["appkey"], headers["appsecret"]) == (KEY, SECRET)
        assert call.kwargs["body"] is None
    else:
        assert call.args == ("POST", "/api/dostk/mrkcond")
        assert headers["api-id"] == "ka10004" and "appsecret" not in headers
        assert json.loads(call.kwargs["body"]) == {"stk_cd": symbol}
    for secret in (KEY, SECRET, TOKEN):
        assert secret not in repr(book) + caplog.text


@pytest.mark.parametrize("ticker_first", [True, False])
def test_token_is_shared_but_decoder_readiness_is_per_method(ticker_first, native, https, monkeypatch):
    book = connection(payload("kiwoom"))
    ticker = connection({"return_code": 0, "stk_cd": "005930", "cur_prc": "70000"})
    data = [ticker, book] if ticker_first else [book, ticker]
    https.side_effect = [token("kiwoom"), *data, *data]
    probes = []
    for name in ("_decoder_preflight", "_book_decoder_preflight"):
        probe = MagicMock(wraps=getattr(_public_client, name))
        monkeypatch.setattr(_public_client, name, probe)
        probes.append(probe)
    c = client("kiwoom")
    methods = [c.fetch_ticker, c.fetch_order_book]
    for method in (methods if ticker_first else methods[::-1]) * 2:
        method("005930")
    assert https.call_count == 5
    for probe in probes:
        probe.assert_called_once_with("kiwoom")


@pytest.mark.parametrize(("broker", "status", "data", "error", "drop"), [
    ("kis", 200, {}, kt.ResponseSchemaError, False),
    ("kis", 200, {"rt_cd": 0}, kt.ResponseSchemaError, False),
    ("kiwoom", 200, {"return_code": False}, kt.ResponseSchemaError, False),
    ("kiwoom", 200, {"return_code": "0"}, kt.ResponseSchemaError, False),
    ("kis", 200, {"rt_cd": "1", "msg_cd": "EGW00201"}, kt.RateLimitExceeded, False),
    ("kiwoom", 200, {"return_code": 8104}, kt.UnsupportedCapability, False),
    ("kiwoom", 200, {"return_code": 99999}, kt.BrokerRejected, False),
    ("kiwoom", 200, {"return_code": 8005}, kt.AuthenticationError, True),
    ("kiwoom", 200, {"return_code": 3, "return_msg": f"[8005:{MESSAGE}]"},
     kt.AuthenticationError, True),
    ("kiwoom", 200, {"return_code": 3, "return_msg": "CODE=8005"}, kt.BrokerRejected, False),
    ("kis", 200, {"rt_cd": "1", "msg_cd": "EGW00123"}, kt.AuthenticationError, True),
    ("kis", 401, {}, kt.AuthenticationError, True),
    ("kiwoom", 429, {}, kt.RateLimitExceeded, False),
    ("kiwoom", 503, {}, kt.BrokerUnavailable, False),
])
def test_error_delivery_and_token_eviction_without_retry(
    broker, status, data, error, drop, https, monkeypatch, caplog,
):
    monkeypatch.setattr(_public_client, "_book_decoder_preflight", lambda broker: True)
    reject = connection({"msg1": MESSAGE, "return_msg": MESSAGE, **data}, status)
    https.side_effect = [token(broker), reject]
    c = client(broker)
    with pytest.raises(error) as caught:
        c.fetch_order_book("005930")
    exc = caught.value
    assert exc.stage == "quote" and exc.delivery is kt.DeliveryState.RESPONSE_RECEIVED
    assert exc.__context__ is exc.__cause__ is None
    for value in (KEY, SECRET, TOKEN, MESSAGE):
        assert value not in str(exc) + repr(vars(exc)) + caplog.text
    assert c._reusable_token() is not drop
    assert https.call_count == 2 and reject.request.call_count == 1


@pytest.mark.parametrize(("broker", "detail"), [
    ("kis", "bidp9: UnverifiedEmptyLevel"),
    ("kiwoom", "sel_fpr_bid: InvalidPrice"),
])
def test_no_silent_repair_or_truncation(broker, detail, native, https):
    data = payload(broker)
    if broker == "kis":
        data["output1"].update(bidp9="0", bidp_rsqn9="0")
    else:
        data["sel_fpr_bid"] = "++70100"
    https.side_effect = [token(broker), connection(data)]
    with pytest.raises(kt.ResponseSchemaError) as caught:
        client(broker).fetch_order_book("005930", limit=1)
    assert caught.value.detail == detail
    assert caught.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
    assert caught.value.__context__ is None and https.call_count == 2


TWO = (OrderBookLevel(Decimal(3), 0), OrderBookLevel(Decimal(4), 0))


@pytest.mark.parametrize("change", [{"broker": "db"}, {"symbol": "000660"}, {"venue": "NXT"},
                                    {"bids": TWO[::-1]}, {"asks": TWO}])
def test_checks_actual_result_after_successful_preflight(change, https, monkeypatch):
    monkeypatch.setattr(_public_client, "_book_decoder_preflight", lambda broker: True)
    good = OrderBook("005930", "KRX", "kis", (OrderBookLevel(Decimal(1), 0),),
                     (OrderBookLevel(Decimal(2), 0),))
    monkeypatch.setattr(_public_client, "decode_offline_order_book_response",
                        lambda *a, **kw: replace(good, **change))
    https.side_effect = [token("kis"), connection(payload("kis"))]
    with pytest.raises(kt.ResponseSchemaError) as caught:
        client("kis").fetch_order_book("005930", limit=1)
    assert caught.value.reason in ("quote_provenance_mismatch", "order_book_depth_mismatch")
    assert caught.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED


def test_write_failure_keeps_unknown_delivery_and_never_replays(https, monkeypatch):
    monkeypatch.setattr(_public_client, "_book_decoder_preflight", lambda broker: True)
    quote = connection({})
    quote.request.side_effect = TimeoutError(MESSAGE)
    https.side_effect = [token("kis"), quote]
    with pytest.raises(kt.TransportError) as caught:
        client("kis").fetch_order_book("005930")
    assert caught.value.delivery is kt.DeliveryState.UNKNOWN
    assert caught.value.stage == "quote" and caught.value.__context__ is None
    assert MESSAGE not in str(caught.value) and https.call_count == 2


@pytest.mark.parametrize("data", [
    b'{"return_code":1,"return_code":0}', b'{"return_code":0,"extra":{"x":1,"x":1}}',
    b'\xff', b'null',
])
def test_malformed_book_envelopes_fail_before_native_decode(data, https, monkeypatch):
    monkeypatch.setattr(_public_client, "_book_decoder_preflight", lambda broker: True)
    decode = MagicMock()
    monkeypatch.setattr(_public_client, "decode_offline_order_book_response", decode)
    https.side_effect = [token("kiwoom"), connection(data)]
    with pytest.raises(kt.ResponseSchemaError) as caught:
        client("kiwoom").fetch_order_book("005930")
    assert caught.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
    decode.assert_not_called()
    assert https.call_count == 2


@pytest.mark.parametrize("broker,header,echo", [
    ("kis", "tr_id", "FHKST01010100"), ("kiwoom", "api-id", None),
    ("kiwoom", "api-id", "ka10001"), ("kiwoom", "api-id", "ka10004, ka10004"),
])
def test_book_must_not_accept_wrong_api_header(broker, header, echo, https, native):
    quote = connection(payload(broker))
    quote.getresponse.return_value.getheader.side_effect = {header: echo}.get
    https.side_effect = [token(broker), quote]
    with pytest.raises(kt.ResponseSchemaError, match="quote_api_id_mismatch"):
        client(broker, "paper").fetch_order_book("005930", limit=1)
    assert https.call_count == 2


def test_kiwoom_signed_book_validates_all_levels_before_limit(native, https):
    data = payload("kiwoom")
    for field in data:
        if field.endswith("_bid"):
            data[field] = ("-" if field.startswith("sel") else "+") + data[field]
    https.side_effect = [token("kiwoom"), connection(data)]
    book = client("kiwoom", "paper").fetch_order_book("005930", limit=1)
    assert book.asks == (OrderBookLevel(Decimal(70100), 9),)
    assert book.bids == (OrderBookLevel(Decimal(70000), 12),)


def _thin_kiwoom_book(bids, asks):
    data = payload("kiwoom")
    for side, count in (("buy", bids), ("sel", asks)):
        for n in range(count + 1, 11):
            part = "fpr" if n == 1 else f"{n}th_pre"
            data[f"{side}_{part}_bid"] = "-0.00" if n % 2 else "+0"
            data[f"{side}_{part}_req"] = "0"
    return data


@pytest.mark.parametrize("bids,asks", [(0, 0), (0, 10), (4, 0), (9, 10), (2, 7)])
@pytest.mark.parametrize("limit", [None, 1, 5, 10])
def test_kiwoom_tail_depth_per_side(bids, asks, limit, native, https):
    https.side_effect = [token("kiwoom"), connection(_thin_kiwoom_book(bids, asks))]
    book = client("kiwoom", "paper").fetch_order_book("005930", limit=limit)
    assert len(book.bids) == min(bids, limit or 10)
    assert len(book.asks) == min(asks, limit or 10)
    if len(book.bids) >= 2:
        assert book.bids[1].quantity == 0


@pytest.mark.parametrize("side", ["buy", "sel"])
def test_kiwoom_gap_beyond_limit_rejected(side, native, https):
    data = payload("kiwoom")
    data[f"{side}_9th_pre_bid"] = data[f"{side}_9th_pre_req"] = "0"
    https.side_effect = [token("kiwoom"), connection(data)]
    with pytest.raises(kt.ResponseSchemaError) as caught:
        client("kiwoom", "paper").fetch_order_book("005930", limit=1)
    assert caught.value.detail == f"{side}_9th_pre_bid: UnverifiedEmptyLevel"


def test_kiwoom_legacy_zero_rejection_is_detected_before_send(native, https, monkeypatch):
    decode = _native.decode_order_book_candidate

    def legacy(broker, symbol, venue, payload, *, limit):
        for key, value in json.loads(payload).items():
            if key.endswith("_bid") and not Decimal(value):
                raise ValueError(f"{key}: UnverifiedEmptyLevel")
        return decode(broker, symbol, venue, payload, limit=limit)

    monkeypatch.setattr(_native, "decode_order_book_candidate", legacy)
    with pytest.raises(kt.UnsupportedCapability, match="native_decoder_unavailable"):
        client("kiwoom", "paper").fetch_order_book("005930")
    https.assert_not_called()


@pytest.mark.parametrize("price,quantity,kind", [
    ("+00", "1", "InvalidPrice"), ("-0.00", "1", "InvalidPrice"),
    ("+-69100", "1", "InvalidPrice"), ("--69100", "1", "InvalidPrice"),
])
def test_kiwoom_invalid_book_price_beyond_limit(price, quantity, kind, native, https, caplog):
    from ktradelink.diagnostics import diagnose

    data = payload("kiwoom")
    data.update(buy_10th_pre_bid=price, buy_10th_pre_req=quantity)
    read = connection(data)
    https.side_effect = [token("kiwoom"), read]
    with pytest.raises(kt.ResponseSchemaError) as caught:
        client("kiwoom", "paper").fetch_order_book("005930", limit=1)
    error = caught.value
    assert error.reason == "quote_rejected_by_decoder"
    assert error.detail == f"buy_10th_pre_bid: {kind}"
    assert error.delivery is kt.DeliveryState.RESPONSE_RECEIVED and error.stage == "quote"
    assert error.__context__ is None and diagnose(error).code == error.reason
    assert price not in repr(error) + repr(vars(error)) + repr(diagnose(error)) + caplog.text
    assert read.request.call_count == 1 and https.call_count == 2


def test_kiwoom_unsigned_only_book_decoder_stops_before_token(native, monkeypatch, https):
    decode = _native.decode_order_book_candidate

    def stale(broker, symbol, venue, payload, *, limit):
        for key, price in json.loads(payload).items():
            if key.endswith("_bid") and price.startswith(("+", "-")):
                raise ValueError(f"{key}: InvalidPrice")
        return decode(broker, symbol, venue, payload, limit=limit)

    monkeypatch.setattr(_native, "decode_order_book_candidate", stale)
    with pytest.raises(kt.UnsupportedCapability, match="native_decoder_unavailable") as caught:
        client("kiwoom", "paper").fetch_order_book("005930")
    assert caught.value.delivery is kt.DeliveryState.NOT_SENT
    https.assert_not_called()


def test_kiwoom_mismatched_header_precedes_book_decoding(native, https):
    data = payload("kiwoom")
    data["sel_fpr_bid"] = "+71234"
    read = connection(data)
    read.getresponse.return_value.getheader.side_effect = {"api-id": "ka10001"}.get
    https.side_effect = [token("kiwoom"), read]
    with pytest.raises(kt.ResponseSchemaError, match="quote_api_id_mismatch"):
        client("kiwoom", "paper").fetch_order_book("005930")


def test_kiwoom_signed_change_field_is_not_a_price(native, https):
    data = payload("kiwoom")
    data["sel_2th_pre_req_pre"] = "-1"
    https.side_effect = [token("kiwoom"), connection(data)]
    assert client("kiwoom", "paper").fetch_order_book("005930", limit=1).asks[0].price == 70100
