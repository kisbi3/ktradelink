"""No HTTPS or real terminal. Only synthetic responses from mocked clients or an isolated HTTPS stub."""

import importlib.util
import os
import socket
import warnings
from dataclasses import replace
from datetime import timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

import ktradelink as kt
from ktradelink.models import Ticker

_TOOL = Path(__file__).resolve().parents[1] / "tools" / "paper_smoke.py"
_SEND = ["--broker", "kiwoom", "--send-paper"]
_KIS = ["--broker", "kis", "--send-paper"]
_MARKER = "SYNTHETIC_PRIVATE_TEXT"
_QUOTE = Ticker("005930", "KRX", "kiwoom", Decimal("73451.12"))


@pytest.fixture
def runner(monkeypatch):
    spec = importlib.util.spec_from_file_location("paper_smoke", _TOOL)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    monkeypatch.setattr(socket, "socket", lambda *a, **kw: pytest.fail("unexpected socket"))
    tool.os = SimpleNamespace(environ={}, fstat=os.fstat, path=os.path)
    tty = SimpleNamespace(isatty=lambda: True)
    tool.sys = SimpleNamespace(stdin=tty, stdout=tty, stderr=tty)
    tool.input = Mock(return_value="SEND PAPER kiwoom 005930")
    monkeypatch.setattr(tool.getpass, "getpass", Mock(side_effect=[_MARKER, _MARKER + "_2"]))
    tool._decoder_preflight = Mock(return_value=True)
    monkeypatch.setattr(tool.kt, "connect", MagicMock())
    client = tool.kt.connect.return_value
    client.broker, client.environment, client.network_enabled = "kiwoom", "paper", True
    client.fetch_ticker.return_value = _QUOTE
    return tool


def _output(capsys):
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    for value in (_MARKER, "73451.12", "https://", "Traceback", "RuntimeError"):
        assert value not in combined
    return combined


def _not_prompted(runner):
    runner.input.assert_not_called()
    runner.getpass.getpass.assert_not_called()
    runner.kt.connect.assert_not_called()


@pytest.mark.parametrize("broker", ["kis", "kiwoom"])
def test_default_checks_only_local_plan_and_decoder(runner, broker, capsys):
    runner.os = None  # Even CI detection and environment reads are unnecessary.
    runner.sys = None
    assert runner.main(["--broker", broker]) == 0
    assert "sent=no" in _output(capsys)
    runner._decoder_preflight.assert_called_once_with(broker)
    _not_prompted(runner)


@pytest.mark.parametrize("args", [
    [], ["--broker", "ls"], ["--broker", "db"], ["--broker", "meritz"], ["--broker", "toss"],
    ["--broker", _MARKER], _SEND + ["--app-key", _MARKER], _SEND + ["--live"],
    _SEND + ["--yes"], _SEND + ["--send-paper"], _SEND + ["--broker", "kis"],
    _SEND + ["--symbol", "000660"], _SEND + ["--kis-expiry-offset=+00:00"],
    ["--broker", "kiwoom", "--show-price"], _SEND + ["--show-price", "--show-price"],
    ["--broker", "kiwoom", "--key-dir", _MARKER], _SEND + ["--key-dir", ""], _SEND + ["--key-dir"],
    _SEND + ["--key-dir", _MARKER, "--key-dir", _MARKER],
    _KIS + ["--kis-expiry-offset=+09:00", "--key-dir", _MARKER],
    ["--broker", "kiwoom", "--send-p"], _KIS, _KIS + ["--kis-expiry-offset=" + _MARKER],
    _KIS + ["--kis-expiry-offset=+14:01"], _KIS + ["--kis-expiry-offset=-12:01"],
    _KIS + ["--kis-expiry-offset=+00:60"], _KIS + ["--kis-expiry-offset=+９:００"],
    _KIS + ["--kis-expiry-offset=09:00"], _KIS + ["--kis-expiry-offset=-00:00"],
    _KIS + ["--kis-expiry-offset=+00:00", "--kis-expiry-offset=+01:00"],
])
def test_bad_argv_refused_without_echo(runner, args, capsys):
    assert runner.main(args) == 2
    assert "Invalid input" in _output(capsys)
    _not_prompted(runner)


@pytest.mark.parametrize("marker", ["CI", "GITHUB_ACTIONS", "GITLAB_CI"])
def test_ci_marker_blocks_even_when_empty(runner, marker):
    runner.os.environ[marker] = ""
    assert runner.main(_SEND) == 2
    _not_prompted(runner)


@pytest.mark.parametrize("name", ["stdin", "stdout", "stderr"])
def test_no_redirection(runner, name):
    setattr(runner.sys, name, SimpleNamespace(isatty=lambda: False))
    assert runner.main(_SEND) == 2
    _not_prompted(runner)


@pytest.mark.parametrize("args", [_SEND, ["--broker", "kis"]])
def test_no_native(runner, args, capsys):
    runner._decoder_preflight.return_value = False
    assert runner.main(args) == 1
    assert "native_decoder_unavailable" in _output(capsys)
    _not_prompted(runner)


@pytest.mark.parametrize("field", ["profile", "origin", "path", "auth", "token", "environment"])
def test_paper_mismatch_checked_before_prompt(runner, field, capsys):
    plan = runner.plan_ticker_request("kiwoom", "005930", environment="paper", venue="KRX")
    bad_auth = replace(plan.auth, token_origin="https://api.kiwoom.com")
    if field == "profile":
        runner.paper_profile = Mock(return_value=replace(runner.paper_profile("kiwoom"),
                                                        state="blocked"))
    elif field == "token":
        runner.authentication_requirements = Mock(return_value=bad_auth)
    else:
        runner.plan_ticker_request = Mock(
            return_value=replace(plan, **{field: bad_auth if field == "auth" else _MARKER})
        )
    assert runner.main(_SEND) == 1
    assert "paper_route_mismatch" in _output(capsys)
    _not_prompted(runner)


def test_confirmation_binds_broker_and_symbol(runner, capsys):
    runner.input.return_value = "SEND PAPER kis 005930"
    assert runner.main(_SEND) == 2
    assert "confirmation_required" in _output(capsys)
    runner.getpass.getpass.assert_not_called()
    runner.kt.connect.assert_not_called()


def test_insecure_getpass_fallback_aborts_before_input(runner, capsys):
    def fallback(prompt):
        warnings.warn(_MARKER, runner.getpass.GetPassWarning, stacklevel=1)
        pytest.fail("echoing fallback was reached")

    runner.getpass.getpass.side_effect = fallback
    assert runner.main(_SEND) == 2
    assert "secure_input_unavailable" in _output(capsys)
    runner.kt.connect.assert_not_called()


@pytest.mark.parametrize("answers", [
    [_MARKER, ""], [" ", _MARKER], [_MARKER, EOFError(_MARKER)],
    [_MARKER, KeyboardInterrupt(_MARKER)], [_MARKER, RuntimeError(_MARKER)],
])
def test_bad_or_interrupted_input_never_connects(runner, answers, capsys):
    runner.getpass.getpass.side_effect = answers
    assert runner.main(_SEND) != 0
    _output(capsys)
    runner.kt.connect.assert_not_called()


@pytest.mark.parametrize("broker,args,offset", [
    ("kiwoom", _SEND, None), ("kis", _KIS + ["--kis-expiry-offset=-03:30"], -210),
    ("kis", _KIS + ["--kis-expiry-offset=+00:00"], 0),
])
def test_approved_shape_uses_one_paced_quote_and_closes(runner, broker, args, offset, capsys):
    runner.input.return_value = f"SEND PAPER {broker} 005930"
    client = runner.kt.connect.return_value
    client.broker = broker
    client.fetch_ticker.return_value = replace(_QUOTE, broker=broker)
    assert runner.main(args) == 0
    assert "ticker_contract=ok" in _output(capsys)
    assert runner.getpass.getpass.call_count == 2
    credentials = runner.kt.connect.call_args.kwargs["credentials"]
    assert type(credentials) is kt.Credentials
    runner.kt.connect.assert_called_once_with(
        broker, environment="paper", credentials=credentials,
        kis_expiry_timezone=None if offset is None else timezone(timedelta(minutes=offset)),
        allow_network=True, accept_unverified=True, rate_limit=True, deadline_ms=10_000, request_budget=None,
        db_production_key_acknowledged=False, db_no_prior_token_acknowledged=False,
        allow_account=False, allow_orders=False,
        allow_live_orders=False, max_order_quantity=None, max_order_value=None, max_order_value_usd=None,
    )
    client.fetch_ticker.assert_called_once_with("005930", venue="KRX", params=None)
    client.close.assert_called_once_with()


def test_client_environment_rechecked(runner):
    client = runner.kt.connect.return_value
    client.environment = "live"
    assert runner.main(_SEND) == 1
    client.fetch_ticker.assert_not_called()


@pytest.mark.parametrize("quote", [
    None, replace(_QUOTE, symbol="000660"), replace(_QUOTE, venue="NXT"),
    replace(_QUOTE, broker="kis"), replace(_QUOTE, last=None), replace(_QUOTE, last=Decimal(0)),
])
def test_invalid_response_fails_with_no_retry(runner, quote, capsys):
    fetch = runner.kt.connect.return_value.fetch_ticker
    fetch.return_value = quote
    assert runner.main(_SEND) == 1
    assert "failed ticker_contract" in _output(capsys)
    fetch.assert_called_once()


@pytest.mark.parametrize("error", [
    RuntimeError(_MARKER),
    kt.TransportError(_MARKER, stage="token", delivery=kt.DeliveryState.UNKNOWN, detail=_MARKER),
    *(kt.ResponseSchemaError(code, stage="quote", delivery=kt.DeliveryState.RESPONSE_RECEIVED,
                             detail=_MARKER) for code in (
        "quote_rejected_by_decoder", "quote_api_id_mismatch", "quote_symbol_unverified"
    )),
])
def test_failure_diagnostic_is_sanitised_and_no_retry(runner, error, capsys):
    ctx = runner.kt.connect.return_value
    fetch = ctx.fetch_ticker
    fetch.side_effect = error
    assert runner.main(_SEND) == 1
    output = _output(capsys)
    if isinstance(error, kt.TransportError):
        assert "stage=token delivery=may_have_been_sent" in output
        assert "next=verify_delivery_before_retry" in output
    if isinstance(error, kt.ResponseSchemaError):
        assert "stage=quote delivery=response_received" in output
    fetch.assert_called_once()
    ctx.close.assert_called_once_with()


@pytest.mark.parametrize("broker", ["kiwoom", "kis"])
def test_book_dry_is_offline_and_method_specific(runner, broker, capsys):
    runner.os = runner.sys = None
    runner._book_decoder_preflight = Mock(return_value=True)
    assert runner.main(["--broker", broker, "--book"]) == 0
    text = _output(capsys)
    assert "method=fetch_order_book" in text and "sent=no" in text
    runner._decoder_preflight.assert_not_called()
    runner._book_decoder_preflight.assert_called_once_with(broker)
    _not_prompted(runner)


@pytest.mark.parametrize("case", ["duplicate", "ci", "offset", "native"])
def test_book_guard_before_any_prompt(runner, capsys, case):
    args = [*_SEND, "--book"]
    if case == "duplicate":
        args.append("--book")
    elif case == "ci":
        runner.os.environ["CI"] = "0"
    elif case == "offset":
        args = [*_KIS, "--book"]
    elif case == "native":
        runner._book_decoder_preflight = Mock(return_value=False)
    assert runner.main(args) == (1 if case == "native" else 2)
    _output(capsys)
    _not_prompted(runner)


@pytest.mark.parametrize("broker", ["kiwoom", "kis"])
@pytest.mark.parametrize("field", [
    "path", "method", "query", "json_body", "limit", "origin", "public_headers", "environment",
])
def test_book_request_drift_fails_closed(runner, broker, field, capsys):
    plan = runner.plan_order_book_request(broker, "005930", environment="paper",
                                          venue="KRX", limit=1)
    runner.plan_order_book_request = Mock(return_value=replace(plan, **{field: _MARKER}))
    args = ["--broker", broker, "--book", "--send-paper"]
    if broker == "kis":
        args.append("--kis-expiry-offset=+00:00")
    assert runner.main(args) == 1
    assert "paper_route_mismatch" in _output(capsys)
    _not_prompted(runner)


def test_book_requires_own_confirmation(runner, capsys):
    runner._book_decoder_preflight = Mock(return_value=True)
    assert runner.main([*_SEND, "--book"]) == 2
    assert "confirmation_required" in _output(capsys)
    runner.getpass.getpass.assert_not_called()
    runner.kt.connect.assert_not_called()


def test_book_changed_origin_after_prompt(runner, capsys):
    runner._book_decoder_preflight = Mock(return_value=True)
    runner.input.return_value = "READ PAPER BOOK kiwoom 005930"
    plan = runner.plan_order_book_request("kiwoom", "005930", environment="paper",
                                          venue="KRX", limit=1)
    runner.plan_order_book_request = Mock(side_effect=[plan, replace(plan, origin="https://other")])
    assert runner.main([*_SEND, "--book"]) == 1
    assert "paper_route_mismatch" in _output(capsys)
    runner.kt.connect.assert_not_called()


@pytest.mark.parametrize("case", ["symbol", "broker", "empty", "timeout", "ok"])
def test_only_requested_book_and_no_retry(runner, case, capsys):
    from ktradelink.models import OrderBook, OrderBookLevel

    runner._book_decoder_preflight = Mock(return_value=True)
    runner.input.return_value = "READ PAPER BOOK kiwoom 005930"
    client = runner.kt.connect.return_value
    client.fetch_order_book.return_value = OrderBook(
        "000660" if case == "symbol" else "005930", "KRX", "kis" if case == "broker" else "kiwoom",
        (OrderBookLevel(Decimal("123"), 1),),
        () if case == "empty" else (OrderBookLevel(Decimal("73451.12"), 2),),
    )
    if case == "timeout":
        client.fetch_order_book.side_effect = TimeoutError(_MARKER)
    assert runner.main([*_SEND, "--book"]) == (0 if case == "ok" else 1)
    text = _output(capsys)
    assert ("book_contract=ok" in text) == (case == "ok")
    client.fetch_order_book.assert_called_once_with("005930", venue="KRX", limit=1, params=None)
    client.fetch_ticker.assert_not_called()
    client.close.assert_called_once_with()


@pytest.mark.parametrize("broker", ["kiwoom", "kis"])
@pytest.mark.parametrize("book", [False, True])
def test_smoke_to_real_engine_decoder_and_fake_https(runner, broker, book, monkeypatch, capsys):
    pytest.importorskip("_ktradelink_native")
    import http.client

    from ktradelink._public_client import connect
    from tests.test_public_fetch_order_book import HOSTS, connection, payload, token
    from tests.test_public_fetch_ticker import QUOTE_BODIES

    monkeypatch.setattr(runner.kt, "connect", connect)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: 1798815600000)
    auth = token(broker)
    data = connection(payload(broker) if book else QUOTE_BODIES[broker])
    factory = MagicMock(side_effect=[auth, data])
    monkeypatch.setattr(http.client, "HTTPSConnection", factory)
    args = ["--broker", broker, "--send-paper"]
    if broker == "kis":
        args.append("--kis-expiry-offset=+09:00")  # synthetic clock only
    if book:
        args.append("--book")
    action = "READ PAPER BOOK" if book else "SEND PAPER"
    runner.input.return_value = f"{action} {broker} 005930"
    status = runner.main(args)
    text = _output(capsys)
    assert status == 0, text
    assert ("book_contract=ok" if book else "ticker_contract=ok") in text
    assert all(value not in text for value in ("70100", "70000", "72000", "SYNTHETIC"))
    assert factory.call_count == 2
    for call in factory.call_args_list:
        assert (call.args[0], call.kwargs["port"]) == HOSTS[broker, "paper"]
    auth.request.assert_called_once()
    data.request.assert_called_once()
    assert auth.request.call_args.args == (
        "POST", "/oauth2/tokenP" if broker == "kis" else "/oauth2/token",
    )
    assert data.request.call_args.args[1].split("?")[0] == {
        ("kiwoom", False): "/api/dostk/stkinfo",
        ("kiwoom", True): "/api/dostk/mrkcond",
        ("kis", False): "/uapi/domestic-stock/v1/quotations/inquire-price",
        ("kis", True): "/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn",
    }[broker, book]


@pytest.mark.parametrize("broker,stage,status,body,reason,code", [
    ("kis", "quote", 200, {"rt_cd": "1", "msg_cd": "EGW99999", "msg1": "PRIVATE"},
     "quote_status_not_success", "EGW99999"),
    ("kis", "quote", 500, {"msg_cd": "EGW00201", "msg1": "PRIVATE"},
     "http_server_error", "EGW00201"),
    ("kis", "token", 403, {"error_code": "EGW00133", "error_description": "PRIVATE"},
     "http_forbidden", "EGW00133"),
    ("kiwoom", "quote", 200, {"return_code": 8999, "return_msg": "PRIVATE"},
     "quote_status_not_success", "8999"),
    ("kiwoom", "token", 403, {"return_code": 8005}, "http_forbidden", "8005"),
    ("kiwoom", "quote", 200, {"return_code": 3, "return_msg": "PRIVATE[8030:PRIVATE] [8005:x]"},
     "quote_status_not_success", "3[8030]"),
    ("kiwoom", "quote", 200, {"return_code": 3, "return_msg": "PRIVATE[8005:PRIVATE]"},
     "broker_token_rejected", "3[8005]"),
    ("kiwoom", "token", 200, {"return_code": 3, "return_msg": "[8001:PRIVATE]"},
     "broker_credentials_rejected", "3[8001]"),
    ("kiwoom", "token", 200, {"return_code": 2, "return_msg": "PRIVATE[8030:PRIVATE]"},
     "broker_environment_mismatch", "2[8030]"),
    ("kiwoom", "quote", 500, {"return_code": "3", "return_msg": "[8030:PRIVATE]"},
     "http_server_error", "3[8030]"),
    ("kiwoom", "quote", 500, {"return_code": 8030, "return_msg": "[8030:PRIVATE]"},
     "http_server_error", "8030"),
    ("kiwoom", "quote", 500, {"return_msg": "[8030:PRIVATE]"}, "http_server_error", None),
    ("kis", "quote", 500, {"msg_cd": "EGW00201", "return_msg": "[8030:PRIVATE]"},
     "http_server_error", "EGW00201"),
    ("kis", "quote", 200, {}, "quote_status_missing", None),
    ("kis", "quote", 502, b"PRIVATE", "http_server_error", None),
    ("kis", "quote", 500, {"msg_cd": "PRIVATE"}, "http_server_error", None),
    ("kis", "token", 403, {"error_code": "ABC12345"}, "http_forbidden", None),
    ("kis", "token", 403, {"error_code": "XYZ54321"}, "http_forbidden", None),
    ("kis", "token", 403, {"error_code": "TOK12345", "access_token": "TOK12345"},
     "http_forbidden", None),
    ("kis", "quote", 500, {"msg_cd": "TOK12345"}, "http_server_error", None),
    ("kis", "quote", 500, {"msg_cd": "A1234\\nPRIVATE"}, "http_server_error", None),
    ("kis", "quote", 500, b'{"msg_cd":"A1234","msg_cd":"A5555"}', "http_server_error", None),
    ("kiwoom", "quote", 500, {"return_code": True}, "http_server_error", None),
])
def test_operator_status_is_bounded_and_private(
        runner, broker, stage, status, body, reason, code, monkeypatch, capsys):
    pytest.importorskip("_ktradelink_native")
    import http.client

    from ktradelink._public_client import connect
    from tests.test_public_fetch_order_book import connection, token

    monkeypatch.setattr(runner.kt, "connect", connect)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: 1798815600000)
    runner.getpass.getpass.side_effect = ["abc12345", "xyz54321"]
    runner.input.return_value = f"SEND PAPER {broker} 005930"
    args = [*_KIS, "--kis-expiry-offset=+09:00"] if broker == "kis" else _SEND
    failure = connection(body, status=status)
    failure.getresponse.return_value.getheader.side_effect = {"api-id": "ka10001"}.get
    auth = token(broker)
    if broker == "kis":
        auth = connection({"access_token": "TOK12345", "token_type": "Bearer",
                           "access_token_token_expired": "2027-01-02 12:01:03"})
    attempts = [failure] if stage == "token" else [auth, failure]
    factory = MagicMock(side_effect=attempts)
    monkeypatch.setattr(http.client, "HTTPSConnection", factory)
    assert runner.main(args) == 1
    output = _output(capsys)
    assert f"stage={stage} delivery=response_received code={reason}" in output
    assert f"http={status}" in output
    assert ("native=" in output) is (code is not None)
    if code is not None:
        assert output.rstrip().endswith(f"native={code}")
    for secret in ("PRIVATE", "ABC12345", "XYZ54321", "TOK12345"):
        assert secret not in output.upper()
    assert factory.call_count == len(attempts)


@pytest.mark.parametrize("message", [
    None, 8030, ["[8030:x]"], "8030", "CODE=8030", "[8030]", "[80300000:x]", "[８０３０:x]", "[80 30:x]",
])
def test_unrecognised_kiwoom_message_adds_nothing(message):
    import json

    from ktradelink._diagnostics import paper_code

    body = json.dumps({"return_code": 3, "return_msg": message}).encode()
    assert paper_code("kiwoom", body, ("secret",)) == "3"


@pytest.mark.parametrize("code,secrets", [(0, ("secret",)), ("0000", ("secret",)), (3, ("8030",))])
def test_kiwoom_marker_needs_a_failure_and_no_secret_overlap(code, secrets):
    import json

    from ktradelink._diagnostics import paper_code

    body = json.dumps({"return_code": code, "return_msg": "[8030:x]"}).encode()
    assert paper_code("kiwoom", body, secrets) == str(code)


@pytest.mark.parametrize("sign", ["", "+", "-"])
def test_show_price_prints_decoded_ticker_magnitudes(runner, sign, monkeypatch, capsys):
    pytest.importorskip("_ktradelink_native")
    import http.client

    from ktradelink._public_client import connect
    from tests.test_public_fetch_order_book import connection, token
    from tests.test_public_fetch_ticker import QUOTE_BODIES

    monkeypatch.setattr(runner.kt, "connect", connect)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: 1798815600000)
    quote = {**QUOTE_BODIES["kiwoom"], "cur_prc": f"{sign}72000", "open_pric": "-0",
             "high_pric": f"{sign}0072100.50", "low_pric": f"{sign}71900"}
    factory = MagicMock(side_effect=[token("kiwoom"), connection(quote)])
    monkeypatch.setattr(http.client, "HTTPSConnection", factory)
    assert runner.main([*_SEND, "--show-price"]) == 0
    lines = _output(capsys).splitlines()
    assert lines[-2:] == [
        "passed broker=kiwoom environment=paper ticker_contract=ok",
        "price last=72000 open=none high=72100.50 low=71900",
    ]
    assert factory.call_count == 2


def _paper_run(runner, monkeypatch, body, *, bearer="TOK12345", keys=("abc12345", "xyz54321"),
               status=200, token_body=None, book=False, args=()):
    """Real engine, transport and decoder over a fake HTTPSConnection."""
    pytest.importorskip("_ktradelink_native")
    import http.client

    from ktradelink._public_client import connect
    from tests.test_public_fetch_order_book import connection

    monkeypatch.setattr(runner.kt, "connect", connect)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: 1798815600000)
    if keys is not None:
        runner.getpass.getpass.side_effect = list(keys)
    runner.input.return_value = f"{'READ PAPER BOOK' if book else 'SEND PAPER'} kiwoom 005930"
    auth = connection(token_body or {"token": bearer, "token_type": "Bearer", "return_code": 0,
                                     "expires_dt": "20270102120103"})
    quote = connection(body, status=status)
    quote.getresponse.return_value.getheader.side_effect = {
        "api-id": "ka10004" if book else "ka10001"}.get
    factory = MagicMock(side_effect=[auth, quote])
    monkeypatch.setattr(http.client, "HTTPSConnection", factory)
    code = runner.main([*_SEND, "--show-price", *args] + (["--book"] if book else []))
    if token_body is None:
        assert f"Bearer {bearer}" in str(quote.request.call_args)
    return code


@pytest.mark.parametrize("case", ["secret", "bearer", "token", "access_token"])
def test_joined_native_code_never_repeats_a_secret(runner, case, monkeypatch, capsys):
    joined = "3[8030]"
    body = {"return_code": 3, "return_msg": "[8030:x]"}
    kwargs = {"secret": {"keys": ("abc12345", joined)}, "bearer": {"bearer": joined}}.get(
        case, {"token_body": {**body, case: joined}})
    assert _paper_run(runner, monkeypatch, body, **kwargs) == 1
    output = _output(capsys)
    assert output.rstrip().endswith("native=3") and joined not in output


def test_marker_needs_a_return_code():
    from ktradelink._diagnostics import paper_code

    assert paper_code("kiwoom", b'{"error_code":"8001","return_msg":"[8030:x]"}', ("s",)) == "8001"


def _ticker_body(**fields):
    from tests.test_public_fetch_ticker import QUOTE_BODIES

    return {**QUOTE_BODIES["kiwoom"], "open_pric": "71900", "high_pric": "0", "low_pric": "0", **fields}


_LONG = "7312345678901234567890"


@pytest.mark.parametrize("field", ["cur_prc", "open_pric"])
@pytest.mark.parametrize("sent,secret", [
    ("-" + _LONG, _LONG), ("-" + _LONG, "-" + _LONG), ("00" + _LONG, "00" + _LONG),
    ("73451", "73451"), ("173451", "73451"),
])
@pytest.mark.parametrize("where", ["key", "secret", "bearer"])
def test_show_price_hides_ticker_values_that_repeat_a_secret(
        runner, field, sent, secret, where, monkeypatch, capsys):
    keys = {"key": (secret, "xyz54321"), "secret": ("abc12345", secret)}.get(
        where, ("abc12345", "xyz54321"))
    bearer = secret if where == "bearer" else "TOK12345"
    assert _paper_run(runner, monkeypatch, _ticker_body(**{field: sent}), keys=keys, bearer=bearer) == 0
    output = _output(capsys)
    assert output.splitlines()[-1] == "price hidden=credential_overlap"
    assert sent.lstrip("-0") not in output


@pytest.mark.parametrize("bearer,line", [
    ("TOK12345", "price best_bid=70000 best_ask=70100"),
    ("70000", "price hidden=credential_overlap"), ("70100", "price hidden=credential_overlap"),
])
def test_show_price_prints_only_the_best_book_level(runner, bearer, line, monkeypatch, capsys):
    from tests.test_public_fetch_order_book import payload

    assert _paper_run(runner, monkeypatch, payload("kiwoom"), bearer=bearer, book=True) == 0
    output = _output(capsys)
    assert output.splitlines()[-1] == line
    assert "TOK12345" not in output


def test_show_price_hides_values_when_the_bearer_is_unknown(runner, capsys):
    runner.kt.connect.return_value._cache.get.side_effect = RuntimeError(_MARKER)
    assert runner.main([*_SEND, "--show-price"]) == 0
    assert _output(capsys).splitlines()[-1] == "price hidden=credential_overlap"


@pytest.mark.parametrize("quote", [None, replace(_QUOTE, symbol="000660"), replace(_QUOTE, last=Decimal(0))])
def test_show_price_never_prints_an_unaccepted_quote(runner, quote, capsys):
    runner.kt.connect.return_value.fetch_ticker.return_value = quote
    assert runner.main([*_SEND, "--show-price"]) == 1
    assert "price last=" not in _output(capsys)


@pytest.mark.parametrize("drift", ["legacy_query", "missing_headers", "wrong_customer"])
def test_kis_smoke_rejects_outdated_or_unreviewed_ticker_shape(runner, capsys, drift):
    plan = runner.plan_ticker_request("kis", "005930", environment="paper", venue="KRX")
    if drift == "legacy_query":
        plan = replace(plan, query=tuple((field.lower(), value) for field, value in plan.query))
    elif drift == "missing_headers":
        plan = replace(plan, public_headers=(("tr_id", "FHKST01010100"),))
    else:
        plan = replace(plan, public_headers=(
            ("tr_id", "FHKST01010100"), ("custtype", "B"), ("tr_cont", ""),
        ))
    runner.plan_ticker_request = Mock(return_value=plan)
    assert runner.main([*_KIS, "--kis-expiry-offset=+00:00"]) == 1
    assert "paper_route_mismatch" in _output(capsys)
    _not_prompted(runner)


_ACCOUNT, _OTHER = "5551230001", "5551230002"


def _key_files(folder, *accounts):
    for account in accounts:
        (folder / f"{account}_appkey.txt").write_bytes(f"KEY-{account}\n".encode())
        (folder / f"{account}_secretkey.txt").write_bytes(f"SECRET-{account}\r\n".encode())
    return [*_SEND, "--key-dir", str(folder)]


def _used(runner):
    pair = runner.kt.connect.call_args.kwargs["credentials"]._pair
    return pair.client_key, pair.client_secret


def _key_output(capsys, folder):
    output = _output(capsys)
    for value in (_ACCOUNT, _OTHER, "KEY-", "SECRET-", str(folder), folder.name):
        assert value not in output
    return output


def test_key_dir_reads_the_only_pair_without_prompting(runner, tmp_path, capsys):
    args = _key_files(tmp_path, _ACCOUNT)
    (tmp_path / "notes.txt").write_text("ignored")
    assert runner.main(args) == 0
    output = _key_output(capsys, tmp_path)
    assert "key_files accounts=1" in output and "ticker_contract=ok" in output
    runner.getpass.getpass.assert_not_called()
    assert _used(runner) == (f"KEY-{_ACCOUNT}", f"SECRET-{_ACCOUNT}")
    runner.kt.connect.return_value.fetch_ticker.assert_called_once()


@pytest.mark.parametrize("answer", ["2", " 0002 ", _OTHER])
def test_key_dir_selects_an_account_by_hidden_ending(runner, tmp_path, answer, capsys):
    args = _key_files(tmp_path, _ACCOUNT, _OTHER)
    runner.getpass.getpass.side_effect = [answer]
    assert runner.main(args) == 0
    assert "key_files accounts=2" in _key_output(capsys, tmp_path)
    assert _used(runner) == (f"KEY-{_OTHER}", f"SECRET-{_OTHER}")


@pytest.mark.parametrize("answer", ["", "9", "555", "*", "-", _MARKER, "\uff12"])
def test_key_dir_never_guesses_an_account(runner, tmp_path, answer, capsys):
    args = _key_files(tmp_path, _ACCOUNT, _OTHER)
    runner.getpass.getpass.side_effect = [answer]
    assert runner.main(args) == 2
    assert "blocked key_account_not_selected" in _key_output(capsys, tmp_path)
    runner.kt.connect.assert_not_called()


def test_key_dir_rejects_an_ambiguous_ending(runner, tmp_path, capsys):
    args = _key_files(tmp_path, "1110001", "2220001")
    runner.getpass.getpass.side_effect = ["0001"]
    assert runner.main(args) == 2
    assert "blocked key_account_not_selected" in _key_output(capsys, tmp_path)
    runner.kt.connect.assert_not_called()


def test_key_dir_accepts_hyphenated_names_and_a_bom(runner, tmp_path, capsys):
    args = _key_files(tmp_path, "5551-0001", "5551-0002")
    (tmp_path / "5551-0002_appkey.txt").write_bytes(b"\xef\xbb\xbfKEY-BOM\r\n")
    runner.getpass.getpass.side_effect = ["10002"]
    assert runner.main(args) == 0
    assert "5551" not in _key_output(capsys, tmp_path)
    assert _used(runner) == ("KEY-BOM", "SECRET-5551-0002")


@pytest.mark.parametrize("case", ["empty", "no_secret", "no_key", "one_unpaired", "plain_names"])
def test_key_dir_needs_complete_pairs(runner, tmp_path, case, capsys):
    args = [*_SEND, "--key-dir", str(tmp_path)]
    if case == "plain_names":
        (tmp_path / "appkey.txt").write_text("K")
        (tmp_path / "secretkey.txt").write_text("S")
    elif case != "empty":
        _key_files(tmp_path, _ACCOUNT, *([_OTHER] if case == "one_unpaired" else []))
        kind = "appkey" if case == "no_key" else "secretkey"
        (tmp_path / f"{_ACCOUNT}_{kind}.txt").unlink()
    assert runner.main(args) == 2
    assert "blocked key_pair_missing" in _key_output(capsys, tmp_path)
    runner.getpass.getpass.assert_not_called()
    runner.kt.connect.assert_not_called()


@pytest.mark.parametrize("kind", ["appkey", "secretkey"])
@pytest.mark.parametrize("content", [
    b"", b" \r\n", b"KEY-A\nKEY-B", b"KEY A", b"\xff\xfeK\x00", "KEY-\uac00".encode(), b"K" * 1025,
])
def test_key_dir_rejects_unusable_files(runner, tmp_path, kind, content, capsys):
    args = _key_files(tmp_path, _ACCOUNT)
    (tmp_path / f"{_ACCOUNT}_{kind}.txt").write_bytes(content)
    assert runner.main(args) == 2
    assert "blocked key_file_unreadable" in _key_output(capsys, tmp_path)
    runner.kt.connect.assert_not_called()


@pytest.mark.parametrize("case", ["missing", "file", "nul"])
def test_key_dir_must_be_a_readable_folder(runner, tmp_path, case, capsys):
    (tmp_path / "file").write_text("x")
    folder = "bad\0path" if case == "nul" else str(tmp_path / case)
    assert runner.main([*_SEND, "--key-dir", folder]) == 2
    assert "blocked key_dir_unavailable" in _key_output(capsys, tmp_path)
    runner.kt.connect.assert_not_called()


@pytest.mark.parametrize("case", ["root", "nested", "link"])
def test_key_dir_inside_the_project_is_refused(runner, tmp_path, case, monkeypatch, capsys):
    project = tmp_path / "project"
    nested = project / "keys"
    nested.mkdir(parents=True)
    _key_files(project, _ACCOUNT)
    _key_files(nested, _ACCOUNT)
    monkeypatch.setattr(runner, "_PROJECT", project)
    folder = {"root": project, "nested": nested, "link": tmp_path / "link"}[case]
    if case == "link":
        try:
            folder.symlink_to(nested, target_is_directory=True)
        except OSError:
            pytest.skip("symlinks unavailable")
    assert runner.main([*_SEND, "--key-dir", str(folder)]) == 2
    assert "blocked key_dir_inside_project" in _key_output(capsys, tmp_path)
    runner.kt.connect.assert_not_called()


def test_project_root_is_this_repository(runner):
    assert runner._PROJECT == _TOOL.parents[1]


@pytest.mark.parametrize("case", ["confirmation", "ci", "redirect", "native"])
def test_key_dir_is_untouched_until_every_guard_passes(runner, tmp_path, case, capsys):
    args = _key_files(tmp_path, _ACCOUNT)
    runner._file_credentials = Mock(side_effect=AssertionError("read too early"))
    if case == "confirmation":
        runner.input.return_value = "yes"
    elif case == "ci":
        runner.os.environ["CI"] = ""
    elif case == "redirect":
        runner.sys.stdout = SimpleNamespace(isatty=lambda: False)
    else:
        runner._decoder_preflight.return_value = False
    assert runner.main(args) == (1 if case == "native" else 2)
    _key_output(capsys, tmp_path)
    runner._file_credentials.assert_not_called()
    runner.kt.connect.assert_not_called()


def _alias(path, target, how):
    path.unlink()
    try:
        path.hardlink_to(target) if how == "hard" else path.symlink_to(target)
    except OSError:
        pytest.skip("links unavailable")


@pytest.mark.parametrize("how", ["symlink", "hard"])
@pytest.mark.parametrize("kinds", [("appkey",), ("secretkey",), ("appkey", "secretkey")])
@pytest.mark.parametrize("source", ["other_account", "project"])
def test_key_dir_refuses_linked_key_files(
        runner, tmp_path, how, kinds, source, monkeypatch, capsys):
    folder, project = tmp_path / "keys", tmp_path / "project"
    folder.mkdir()
    project.mkdir()
    monkeypatch.setattr(runner, "_PROJECT", project)
    args = _key_files(folder, _ACCOUNT, _OTHER)
    _key_files(project, _OTHER)
    for kind in kinds:
        target = (folder if source == "other_account" else project) / f"{_OTHER}_{kind}.txt"
        _alias(folder / f"{_ACCOUNT}_{kind}.txt", target, how)
    runner._read_key = Mock(side_effect=AssertionError("key read"))
    runner.getpass.getpass.side_effect = ["0001"]
    assert runner.main(args) == 2
    assert "blocked key_file_unsafe" in _key_output(capsys, tmp_path)
    runner._read_key.assert_not_called()
    runner.kt.connect.assert_not_called()


def test_key_dir_refuses_a_folder_in_place_of_a_file(runner, tmp_path, capsys):
    args = _key_files(tmp_path, _ACCOUNT)
    path = tmp_path / f"{_ACCOUNT}_secretkey.txt"
    path.unlink()
    path.mkdir()
    assert runner.main(args) == 2
    assert "blocked key_file_unsafe" in _key_output(capsys, tmp_path)
    runner.kt.connect.assert_not_called()


def test_key_dir_refuses_a_file_replaced_before_opening(runner, tmp_path, monkeypatch, capsys):
    args = _key_files(tmp_path, _ACCOUNT)
    other = tmp_path / "replacement"
    other.write_bytes(b"KEY-REPLACED")
    real_open = Path.open

    def swapped(path, *a, **kw):
        if path.name.endswith("_appkey.txt") and other.exists():
            os.replace(other, path)
        return real_open(path, *a, **kw)

    monkeypatch.setattr(Path, "open", swapped)
    assert runner.main(args) == 2
    assert "blocked key_file_unsafe" in _key_output(capsys, tmp_path)
    runner.kt.connect.assert_not_called()


def test_reparse_points_are_not_plain_files(runner, tmp_path):
    import stat

    path = tmp_path / "file"
    path.write_bytes(b"x")
    info = path.lstat()
    fields = {name: getattr(info, name) for name in ("st_mode", "st_nlink", "st_ino")}
    assert runner._plain(SimpleNamespace(**fields, st_file_attributes=0))
    assert not runner._plain(SimpleNamespace(
        **fields, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT))


def test_key_dir_counts_names_in_any_letter_case(runner, tmp_path, capsys):
    args = _key_files(tmp_path, _ACCOUNT)
    (tmp_path / f"{_OTHER}_APPKEY.TXT").write_bytes(b"KEY-UPPER")
    (tmp_path / f"{_OTHER}_SecretKey.Txt").write_bytes(b"SECRET-UPPER")
    runner.getpass.getpass.side_effect = ["0002"]
    assert runner.main(args) == 0
    assert "key_files accounts=2" in _key_output(capsys, tmp_path)
    assert _used(runner) == ("KEY-UPPER", "SECRET-UPPER")


def test_key_dir_refuses_names_that_differ_only_in_case(runner, tmp_path, capsys):
    args = _key_files(tmp_path, _ACCOUNT)
    (tmp_path / f"{_ACCOUNT}_APPKEY.txt").write_bytes(b"KEY-UPPER")
    if len(list(tmp_path.iterdir())) == 2:
        pytest.skip("case-insensitive filesystem")
    assert runner.main(args) == 2
    assert "blocked key_file_ambiguous" in _key_output(capsys, tmp_path)
    runner.kt.connect.assert_not_called()


def _named_files(folder, *accounts):
    for account in accounts:  # Contents unrelated to the names.
        (folder / f"{account}_appkey.txt").write_bytes(b"abc12345")
        (folder / f"{account}_secretkey.txt").write_bytes(b"xyz54321")
    return {"keys": ["0001"] if len(accounts) > 1 else None, "args": ("--key-dir", str(folder))}


@pytest.mark.parametrize("accounts,sent", [
    ((_ACCOUNT,), _ACCOUNT), ((_ACCOUNT,), "-" + _ACCOUNT), ((_ACCOUNT,), "1" + _ACCOUNT),
    ((_ACCOUNT,), "55512300.01"), ((_ACCOUNT,), _ACCOUNT[:8]),
    (("5551-230001",), _ACCOUNT), (("0055512300",), "55512300"),
    ((_ACCOUNT, _OTHER), _OTHER),
])
@pytest.mark.parametrize("field", ["cur_prc", "open_pric"])
def test_show_price_hides_values_that_repeat_a_file_account(
        runner, tmp_path, accounts, sent, field, monkeypatch, capsys):
    kwargs = _named_files(tmp_path, *accounts)
    assert _paper_run(runner, monkeypatch, _ticker_body(**{field: sent}), **kwargs) == 0
    output = _output(capsys)
    assert output.splitlines()[-1] == "price hidden=credential_overlap"
    assert sent.lstrip("-") not in output


@pytest.mark.parametrize("accounts,code,message", [
    (("55512301",), 55512301, ""), (("5551-2301",), "55512301", ""),
    (("55512301",), "-55512301", ""), ((_ACCOUNT,), _ACCOUNT[:8], ""),
    (("38030",), 3, "[8030:x]"), (("55512301", "66600001"), "55512301", ""),
])
def test_native_code_never_repeats_a_file_account(
        runner, tmp_path, accounts, code, message, monkeypatch, capsys):
    kwargs = _named_files(tmp_path, *accounts)
    body = {"return_code": code, "return_msg": message}
    assert _paper_run(runner, monkeypatch, body, status=500, **kwargs) == 1
    output = _output(capsys)
    assert "http=500" in output and "native=" not in output


def test_file_accounts_leave_unrelated_output_visible(runner, tmp_path, monkeypatch, capsys):
    kwargs = _named_files(tmp_path, _ACCOUNT)
    assert _paper_run(runner, monkeypatch, _ticker_body(cur_prc="-72000"), **kwargs) == 0
    assert "price last=72000 open=71900" in _output(capsys)
    body = {"return_code": 3, "return_msg": "[8030:x]"}
    assert _paper_run(runner, monkeypatch, body, **kwargs) == 1
    assert _output(capsys).rstrip().endswith("native=3[8030]")
