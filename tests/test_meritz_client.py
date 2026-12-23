"""Public client tests with a fake TLS boundary and no real device or account."""

import asyncio
import json
import pickle
import uuid
from decimal import Decimal

import pytest

import ktradelink as kt
from ktradelink import _https_transport as wire
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.diagnostics import diagnose
from tests.test_meritz_wire import DEVICE, NAMED, TOKEN
from tests.test_public_fetch_ticker import Clock, body, connection, serve

QUOTE = {"rsp_cd": "0000", "data": {"shrn_iscd": "005930", "stck_prpr": 71000, "acml_vol": 0}}
MESSAGE = "UPSTREAM_PRIVATE_SAMPLE"


def credentials(device=DEVICE):
    return kt.Credentials("TEST_KEY", "TEST_SECRET", meritz_mac_address=device)


def client(**kw):
    return kt.connect("meritz", environment="live", credentials=credentials(), allow_network=True,
                      accept_unverified=True, **kw)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("unexpected network or device discovery")
    monkeypatch.setattr(uuid, "getnode", reject)
    monkeypatch.setattr("http.client.HTTPSConnection", reject)


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)
    monkeypatch.setattr("ktradelink._public_client._book_decoder_preflight", lambda _: True)


def clean(error):
    assert error.__cause__ is None and error.__context__ is None
    rendered = repr((error, vars(error), diagnose(error)))
    for marker in (DEVICE, "TEST_KEY", "TEST_SECRET", TOKEN["access_token"], MESSAGE):
        assert marker not in rendered


def test_no_discovery_or_network_by_default():
    with kt.connect("meritz", environment="live", credentials=credentials(None)) as c:
        with pytest.raises(kt.NetworkDisabled):
            c.fetch_ticker("005930")
    with pytest.raises(kt.UnsupportedCapability, match="meritz_explicit_device_required"):
        kt.connect("meritz", environment="live", credentials=credentials(None),
                   allow_network=True, accept_unverified=True)
    with pytest.raises(kt.UnsupportedCapability, match="unverified_capability_not_acknowledged"):
        kt.connect("meritz", environment="live", credentials=credentials(), allow_network=True)
    with pytest.raises(kt.UnsupportedCapability):
        kt.connect("meritz", environment="paper", credentials=credentials())
    with pytest.raises(kt.InvalidParameter, match="device_only_for_meritz"):
        kt.connect("ls", environment="live", credentials=credentials())
    with pytest.raises(kt.InvalidParameter) as failure:
        credentials(MESSAGE)
    clean(failure.value)
    assert DEVICE not in repr(credentials())
    with pytest.raises(TypeError):
        pickle.dumps(credentials())


def test_real_decoder_get_only_with_pinned_origin_and_reuse(monkeypatch):
    pytest.importorskip("_ktradelink_native")
    token, first, second = (connection(data=body(r)) for r in [TOKEN, QUOTE, QUOTE])
    factory = serve(monkeypatch, token, first, second)
    with client(deadline_ms=5000) as c:
        for _ in range(2):
            result = c.fetch_ticker("005930")
            assert result.last == Decimal("71000") and result.volume == 0
            assert (result.broker, result.venue, result.symbol) == ("meritz", "KRX", "005930")
            assert DEVICE not in repr((c, result))
        with pytest.raises(kt.UnsupportedCapability):
            c.fetch_ohlcv("005930", since=0, until=1, adjustment="adjusted")
    assert factory.call_count == 3
    for call in factory.call_args_list:
        assert call.args == ("openapi.imeritz.com",)
        assert call.kwargs["port"] == 9443 and call.kwargs["context"].check_hostname
    assert DEVICE not in str(token.request.call_args)
    for q in [first, second]:
        assert q.request.call_args.args == ("GET", "/market/v1/prices?mrkt_div_code=J&iscd=005930")
        assert q.request.call_args.kwargs["headers"] == {
            "authorization": "Bearer " + TOKEN["access_token"], "mac_address": DEVICE,
            **dict(NAMED),
        }


@pytest.mark.parametrize("status", [500, 200])
@pytest.mark.parametrize("code,kind,drop", [
    ("EGW00121", kt.AuthenticationError, True), ("EGW00123", kt.AuthenticationError, True),
    ("EGW00200", kt.RateLimitExceeded, False), ("EGW00201", kt.RateLimitExceeded, False),
    ("ZZZ99999", kt.BrokerRejected, False),
])
def test_rejections_never_retry_or_expose_values(monkeypatch, ready, code, kind, drop, status):
    rejection = {"rsp_cd": code, "rsp_msg": MESSAGE + DEVICE, "rsp_sub_msg": MESSAGE}
    factory = serve(monkeypatch, connection(data=body(TOKEN)), connection(status, body(rejection)))
    c = client(deadline_ms=5000)
    with pytest.raises(kind) as failed:
        c.fetch_ticker("005930")
    clean(failed.value)
    assert failed.value.stage == "quote" and failed.value.detail == f"rsp_cd: {code}"
    assert failed.value.delivery is kt.DeliveryState.RESPONSE_RECEIVED
    assert factory.call_count == 2
    assert bool(c._reusable_token()) is not drop


@pytest.mark.parametrize("payload", [
    b"NOT JSON", b'{"rsp_cd":"EGW00123","rsp_cd":"EGW00121"}',
    b'{"rsp_cd":"EGW00121","data":{}}', b'{"rsp_cd":"0000"}', b'{"rsp_cd":123}',
    b'{"rsp_cd":"EGW00121","rsp_sub_msg":1}', b"X" * (wire.MAX_RESPONSE_BYTES + 1),
])
def test_untrusted_500_envelope_cannot_select_auth_failure(monkeypatch, ready, payload):
    serve(monkeypatch, connection(data=body(TOKEN)), connection(500, payload))
    c = client()
    with pytest.raises(kt.BrokerUnavailable) as failed:
        c.fetch_ticker("005930")
    clean(failed.value)
    assert c._reusable_token()


def test_meritz_token_error_never_continues_to_quote(monkeypatch, ready):
    error = {"rsp_cd": "EGW00200", "rsp_msg": MESSAGE}
    factory = serve(monkeypatch, connection(500, body(error)))
    with pytest.raises(kt.RateLimitExceeded) as caught:
        client().fetch_ticker("005930")
    clean(caught.value)
    assert caught.value.stage == "token" and factory.call_count == 1


def test_timeout_after_parsed_meritz_expiry_drops_token(monkeypatch, ready):
    ticks = Clock(1_000_000)
    monkeypatch.setattr(wire, "_elapsed_ns", ticks)
    rejection = connection(500, body({"rsp_cd": "EGW00123"}))
    rejection.close.side_effect = lambda: setattr(ticks, "now", ticks.now + 1_000_000_000)
    serve(monkeypatch, connection(data=body(TOKEN)), rejection)
    c = client(deadline_ms=1000)
    with pytest.raises(kt.TransportError, match="deadline_exceeded"):
        c.fetch_ticker("005930")
    assert not c._reusable_token()


@pytest.mark.parametrize("change", [
    {"shrn_iscd": ""}, {"shrn_iscd": None}, {"shrn_iscd": "000660"}, {"shrn_iscd": MESSAGE},
    {"stck_prpr": "-71000"}, {"stck_prpr": 100.2},
])
def test_unverified_success_never_becomes_a_ticker(monkeypatch, change):
    pytest.importorskip("_ktradelink_native")
    data = json.loads(body(QUOTE))
    data["data"].update(change)
    serve(monkeypatch, connection(data=body(TOKEN)), connection(data=body(data)))
    with pytest.raises(kt.ResponseSchemaError) as caught:
        client().fetch_ticker("005930")
    clean(caught.value)


def book_payload(**change):
    data = {"shrn_iscd": "005930", "prpr_hour": "153000"}
    for rank in range(1, 11):
        suffix = "" if rank == 1 else str(rank)
        data |= {f"askp{suffix}": 71000 + 100 * rank, f"bidp{suffix}": 71000 - 100 * rank,
                 f"askp_rsqn{rank}": rank, f"bidp_rsqn{rank}": 0}
    return {"rsp_cd": "0000", "rsp_msg": MESSAGE, "data": data | change}


def test_order_book_is_one_pinned_krx_get(monkeypatch):
    pytest.importorskip("_ktradelink_native")
    token, quote = connection(data=body(TOKEN)), connection(data=body(book_payload()))
    factory = serve(monkeypatch, token, quote)
    with client(deadline_ms=5000) as c:
        book = c.fetch_order_book("005930", limit=2)
    assert [(level.price, level.quantity) for level in book.asks] == [(71100, 1), (71200, 2)]
    assert [(level.price, level.quantity) for level in book.bids] == [(70900, 0), (70800, 0)]
    assert (book.broker, book.venue, book.symbol, book.timestamp) == (
        "meritz", "KRX", "005930", None)
    assert quote.request.call_args.args == (
        "GET", "/market/v1/orderbook?mrkt_div_code=J&iscd=005930")
    assert quote.request.call_args.kwargs["headers"] == {
        "authorization": "Bearer " + TOKEN["access_token"], "mac_address": DEVICE,
        **dict(NAMED),
    }
    assert factory.call_count == 2


@pytest.mark.parametrize("change", [
    # An unregistered code still answers "0000", with an empty echo and zeros.
    {"shrn_iscd": ""}, {"shrn_iscd": "000660"}, {"askp9": 0, "askp_rsqn9": 0},
    {"askp10": 0}, {"askp10": 0, "askp_rsqn10": None}, {"askp10": -1, "askp_rsqn10": 0},
    {"askp": "71100"}, {"askp": -71100}, {"bidp_rsqn1": -1}, {"askp2": 71100}, {"bidp10": None},
])
def test_order_book_rejects_untrusted_rows(monkeypatch, change):
    pytest.importorskip("_ktradelink_native")
    serve(monkeypatch, connection(data=body(TOKEN)), connection(data=body(book_payload(**change))))
    with client() as c:
        with pytest.raises(kt.ResponseSchemaError) as failed:
            c.fetch_order_book("005930")
        clean(failed.value)


def empty_ranks(asks, bids):
    change = {}
    for side, count in (("ask", asks), ("bid", bids)):
        for rank in range(count + 1, 11):
            change[f"{side}p{'' if rank == 1 else rank}"] = change[f"{side}p_rsqn{rank}"] = 0
    return change


@pytest.mark.parametrize("asks,bids", [(0, 10), (10, 0), (0, 0), (3, 7), (9, 10)])
@pytest.mark.parametrize("limit", [None, 1, 5])
def test_order_book_omits_empty_tail_per_side(monkeypatch, asks, bids, limit):
    pytest.importorskip("_ktradelink_native")
    answer = book_payload(**empty_ranks(asks, bids))
    serve(monkeypatch, connection(data=body(TOKEN)), connection(data=body(answer)))
    with client() as c:
        book = c.fetch_order_book("005930", limit=limit)
    assert (len(book.asks), len(book.bids)) == (min(asks, limit or 10), min(bids, limit or 10))


def test_order_book_gap_beyond_limit_is_rejected(monkeypatch):
    pytest.importorskip("_ktradelink_native")
    answer = book_payload(askp9=0, askp_rsqn9=0)
    serve(monkeypatch, connection(data=body(TOKEN)), connection(data=body(answer)))
    with client() as c, pytest.raises(kt.ResponseSchemaError) as failed:
        c.fetch_order_book("005930", limit=1)
    assert failed.value.detail == "askp9: UnverifiedEmptyLevel"


def test_build_that_refuses_empty_tails_stops_before_token(monkeypatch):
    pytest.importorskip("_ktradelink_native")
    from ktradelink import _native

    decode = _native.decode_order_book_candidate

    def older(broker, symbol, venue, payload, *, limit):
        for key, value in json.loads(payload)["data"].items():
            if key.startswith(("askp", "bidp")) and "rsqn" not in key and value == 0:
                raise ValueError(f"{key}: UnverifiedEmptyLevel")
        return decode(broker, symbol, venue, payload, limit=limit)

    monkeypatch.setattr(_native, "decode_order_book_candidate", older)
    factory = serve(monkeypatch)
    with client() as c, pytest.raises(kt.UnsupportedCapability, match="native_decoder_unavailable"):
        c.fetch_order_book("005930")
    factory.assert_not_called()


# The publisher's own MCP catalogue: NUL bytes in rsp_cd, empty rsp_msg, valid data.
@pytest.mark.parametrize("code", ["\0", "\0\0\0\0", "0000\0", "\0\x12x"])
def test_damaged_code_still_yields_the_quote(monkeypatch, code):
    pytest.importorskip("_ktradelink_native")
    damaged = {"rsp_cd": code, "rsp_msg": ""}
    serve(monkeypatch, connection(data=body(TOKEN)), connection(data=body(QUOTE | damaged)),
          connection(data=body(book_payload() | damaged)))
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("test", 0))
    with client() as c:
        assert c.fetch_ticker("005930").last == 71000
        assert c.fetch_order_book("005930").asks[0].price == 71100


@pytest.mark.parametrize("answer", [
    {"rsp_cd": "\0", "rsp_msg": MESSAGE},
    {"rsp_cd": "\0", "data": {"shrn_iscd": "", "stck_prpr": 0}},
    {"rsp_cd": "\0", "data": {"shrn_iscd": "000660", "stck_prpr": 1}},
])
def test_damaged_code_never_replaces_the_symbol_echo(monkeypatch, answer):
    pytest.importorskip("_ktradelink_native")
    serve(monkeypatch, connection(data=body(TOKEN)), connection(data=body(answer)))
    with pytest.raises(kt.ResponseSchemaError) as failed:
        client().fetch_ticker("005930")
    clean(failed.value)


@pytest.mark.parametrize("code", ["", " ", "\x01", "5820"])
def test_other_codes_are_still_refused(monkeypatch, ready, code):
    serve(monkeypatch, connection(data=body(TOKEN)), connection(data=body(QUOTE | {"rsp_cd": code})))
    with pytest.raises(kt.BrokerRejected, match="quote_status_not_success"):
        client().fetch_ticker("005930")


@pytest.mark.parametrize("deadline", [None, 5000])
@pytest.mark.parametrize("status,kind", [(400, kt.TransportError), (401, kt.AuthenticationError),
                                         (403, kt.PermissionDenied)])
def test_bad_app_key_shows_its_code(monkeypatch, ready, status, kind, deadline):
    refusal = {"rsp_cd": "EGW00103", "rsp_msg": MESSAGE + DEVICE}
    factory = serve(monkeypatch, connection(status, body(refusal)))
    with pytest.raises(kind) as failed:
        client(deadline_ms=deadline).fetch_ticker("005930")
    clean(failed.value)
    assert (failed.value.stage, failed.value.detail) == ("token", "rsp_cd: EGW00103")
    assert factory.call_count == 1


@pytest.mark.parametrize("code,shown", [
    ("IGW50024", "rsp_cd: IGW50024"), ("2611", "rsp_cd: 2611"),
    ("12345678", None), ("TESTKEY1", None), ("egw00201", None),
])
@pytest.mark.parametrize("deadline", [None, 5000])
def test_only_published_code_forms_are_shown(monkeypatch, ready, code, shown, deadline):
    serve(monkeypatch, connection(data=body(TOKEN)), connection(500, body({"rsp_cd": code})))
    with client(deadline_ms=deadline) as c:
        with pytest.raises(kt.BrokerRejected) as failed:
            c.fetch_ticker("005930")
    clean(failed.value)
    assert failed.value.detail == shown


@pytest.mark.parametrize("answer,shown", [
    ({}, "token: access_token"), (TOKEN | {"access_token": MESSAGE + " "}, "token: access_token"),
    (TOKEN | {"token_type": MESSAGE}, "token: token_type"),
    (TOKEN | {"expires_in": MESSAGE}, "token: expires_in"),
    ({"access_token": MESSAGE}, "token: expires_in"), ([MESSAGE], "token: json"),
    ({"error": MESSAGE}, "token: error"),
    ({"rsp_cd": "EGW00103", "rsp_msg": MESSAGE}, "rsp_cd: EGW00103"),
    ({"rsp_cd": MESSAGE, MESSAGE: MESSAGE}, "token: rsp_cd"),
    *((TOKEN | {"rsp_cd": code, "rsp_msg": MESSAGE}, f"rsp_cd: {code}")
      for code in ("EGW00103", "EGW00123", "EGW00201", "IGW50024", "0760")),
    *((TOKEN | {"rsp_cd": code}, "token: rsp_cd")
      for code in (MESSAGE, "\0\0", " ", "EGW00103 ", 0, False, [])),
    *((TOKEN | {"code": code}, "token: code") for code in (MESSAGE, "", 401, "401", False, True, [], 0.0)),
])
@pytest.mark.parametrize("deadline", [None, 5000])
@pytest.mark.parametrize("read", ["fetch_ticker", "fetch_order_book"])
def test_refused_token_is_never_used(monkeypatch, ready, answer, shown, deadline, read):
    factory = serve(monkeypatch, connection(data=body(answer)), connection(data=body(answer)))
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("test", 0))
    with client(deadline_ms=deadline) as c:
        for sent in (1, 2):  # The second call asks for a new token: nothing was cached.
            with pytest.raises(kt.ResponseSchemaError, match="token_response_invalid") as failed:
                getattr(c, read)("005930")
            clean(failed.value)
            assert (failed.value.stage, failed.value.detail) == ("token", shown)
            assert factory.call_count == sent


@pytest.mark.parametrize("read", ["fetch_ticker", "fetch_order_book"])
def test_refused_token_is_never_used_async(monkeypatch, ready, read):
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *_args: ("test", 0))
    answer = TOKEN | {"rsp_cd": "EGW00103", "rsp_msg": MESSAGE}
    factory = serve(monkeypatch, connection(data=body(answer)), connection(data=body(answer)))

    async def main():
        async with AsyncBrokerEngine(environment="live") as engine:
            engine.add_broker("meritz", credentials=credentials(), allow_network=True,
                              accept_unverified=True)
            for sent in (1, 2):
                with pytest.raises(kt.ResponseSchemaError) as failed:
                    await getattr(engine, read)("meritz", "005930")
                clean(failed.value)
                assert (failed.value.stage, failed.value.detail) == ("token", "rsp_cd: EGW00103")
                assert factory.call_count == sent

    asyncio.run(main())


def test_caller_can_name_the_program(monkeypatch, ready):
    pytest.importorskip("_ktradelink_native")
    token, quote = connection(data=body(TOKEN)), connection(data=body(QUOTE))
    serve(monkeypatch, token, quote)
    named = kt.Credentials("TEST_KEY", "TEST_SECRET", meritz_mac_address=DEVICE,
                           meritz_client_name="my-app/1.0")
    with kt.connect("meritz", environment="live", credentials=named, allow_network=True,
                    accept_unverified=True) as c:
        c.fetch_ticker("005930")
    for call in (token.request.call_args, quote.request.call_args):
        assert call.kwargs["headers"]["user-agent"] == "my-app/1.0"
        assert call.kwargs["headers"]["accept"] == "*/*"


@pytest.mark.parametrize("name", ["", " ", "my app", "/1.0", "app/", "a/b/c", "app\r\nx: y", "app\n",
                                  "내앱", "a" * 65, "app/" + "1" * 33, "a@b.c", 1, True, b"app"])
def test_program_name_is_one_plain_header_value(name):
    with pytest.raises(kt.InvalidParameter, match="invalid_meritz_client_name"):
        kt.Credentials("TEST_KEY", "TEST_SECRET", meritz_client_name=name)


@pytest.mark.parametrize("broker", ["kis", "kiwoom", "ls", "db", "toss"])
def test_program_name_is_only_for_meritz(broker):
    named = kt.Credentials("TEST_KEY", "TEST_SECRET", meritz_client_name="my-app/1.0")
    with pytest.raises(kt.InvalidParameter, match="client_name_only_for_meritz"):
        kt.connect(broker, environment="live", credentials=named)


@pytest.mark.parametrize("deadline", [None, 5000])
@pytest.mark.parametrize("read", ["fetch_ticker", "fetch_order_book"])
@pytest.mark.parametrize("stage", ["token", "quote"])
def test_block_page_is_named_and_never_retried(monkeypatch, ready, deadline, read, stage):
    page = f"\r\n <html><body>{MESSAGE} blocked</body></html>".encode()
    answers = [connection(data=page)]
    if stage == "quote":
        answers.insert(0, connection(data=body(TOKEN)))
    factory = serve(monkeypatch, *answers)
    with client(deadline_ms=deadline) as c:
        with pytest.raises(kt.BrokerRejected, match="broker_answered_with_web_page") as failed:
            getattr(c, read)("005930")
    clean(failed.value)
    assert failed.value.stage == stage
    assert diagnose(failed.value).code == "broker_answered_with_web_page"
    assert factory.call_count == len(answers)


def test_paper_stays_closed():
    with pytest.raises(kt.UnsupportedCapability):
        kt.connect("meritz", environment="paper", credentials=credentials(), allow_network=True,
                   accept_unverified=True)
    rows = {(c.method, c.environment): c.state for c in kt.capabilities("meritz")}
    assert {key for key, state in rows.items() if state != "unsupported"} == {
        (method, "live") for method in ("fetch_ticker", "fetch_order_book", "fetch_ohlcv",
                                        "fetch_minute_ohlcv", "fetch_tick_ohlcv",
                                        "fetch_balance", "fetch_positions",
                                        "fetch_open_orders", "fetch_fills",
                                        "create_order", "amend_order", "cancel_order")}
