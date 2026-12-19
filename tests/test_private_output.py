"""Exercise public output surfaces with synthetic canaries and a fake TLS boundary."""

import asyncio
import logging
import traceback
from threading import Event

import pytest

import ktradelink as kt
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.diagnostics import diagnose, recovery_hint
from ktradelink.engine import BrokerEngine
from tests.test_public_fetch_ticker import (
    KEY,
    NOW_MS,
    QUOTE_BODIES,
    SECRET,
    SECRETS,
    TOKEN_BODIES,
    UPSTREAM,
    body,
    connection,
    serve,
)


@pytest.fixture
def outputs(monkeypatch, caplog, capsys):
    # The loop can still create a local socketpair. No external socket may open.
    def reject(*args, **kwargs):
        pytest.fail("unexpected network")

    monkeypatch.setattr("socket.create_connection", reject)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: NOW_MS)
    caplog.set_level(logging.DEBUG)
    rendered = []
    yield rendered
    rendered.append(repr(capsys.readouterr()))
    assert not has_marker(rendered, caplog), "synthetic marker reached public output"


def has_marker(rendered, caplog):
    # caplog.records during fixture cleanup contains only teardown records.
    lines = list(rendered)
    for phase in ("setup", "call", "teardown"):
        for record in caplog.get_records(phase):
            lines.extend((logging.Formatter().format(record), repr((record.msg, record.args))))
    output = "\n".join(lines).casefold()
    return any(marker.casefold() in output for marker in SECRETS)


@pytest.fixture
def positive_control(caplog):
    yield
    assert has_marker([], caplog), "call-phase marker missed during cleanup"


@pytest.mark.parametrize("source", ["args", "exception"])
def test_capture_detects_call_phase_logs_during_cleanup(positive_control, source):
    if source == "args":
        logging.warning("synthetic control %s", KEY.lower())
    else:
        try:
            raise ValueError(UPSTREAM)
        except ValueError:
            logging.exception("synthetic control")


def capture_error(outputs, error):
    # 'from None' suppresses display but still leaves __context__ reachable.
    seen = set()
    stack = [error]
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        outputs.extend((repr((current, current.args, vars(current))), str(current)))
        outputs.extend(traceback.format_exception(current))
        stack.extend(e for e in (current.__cause__, current.__context__) if e is not None)
    if isinstance(error, kt.KTradeLinkError):
        diagnostic = diagnose(error)
        outputs.append(repr((diagnostic, recovery_hint(diagnostic))))


def register(engine, outputs):
    credentials = kt.Credentials(KEY, SECRET)
    engine.add_broker("kiwoom", credentials=credentials, allow_network=True, accept_unverified=True)
    outputs.append(repr((credentials, engine, engine.status("kiwoom"))))


@pytest.mark.parametrize("case", ["success", "auth", "quote", "disconnect"])
def test_session_outputs(monkeypatch, case, outputs):
    pytest.importorskip("_ktradelink_native")
    auth = connection(data=body(TOKEN_BODIES["kiwoom"]))
    quote = connection(data=body(dict(QUOTE_BODIES["kiwoom"], return_msg=UPSTREAM)))
    if case == "auth":
        auth = connection(data=body({"return_code": 1, "return_msg": UPSTREAM}))
    if case == "quote":
        quote = connection(data=body({"return_code": 1, "return_msg": UPSTREAM}))
    if case == "disconnect":
        quote = connection(getresponse=OSError(" ".join(SECRETS)))
    factory = serve(monkeypatch, auth, quote)
    with BrokerEngine(environment="paper") as engine:
        register(engine, outputs)
        if case == "success":
            ticker = engine.fetch_ticker("kiwoom", "005930")
            assert ticker.last == 72000
            outputs.append(repr((ticker, ticker.info)))
        else:
            with pytest.raises(kt.KTradeLinkError) as caught:
                engine.fetch_ticker("kiwoom", "005930")
            capture_error(outputs, caught.value)
        outputs.append(repr((engine, engine.status("kiwoom"))))
    assert factory.call_count == (1 if case == "auth" else 2)
    outputs.append(repr(engine))


def test_cancel_during_token_response_and_late_failure(monkeypatch, outputs):
    monkeypatch.setattr("ktradelink._public_client._decoder_preflight", lambda _: True)

    async def scenario():
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), Event()
        unhandled = []
        loop.set_exception_handler(lambda _, context: unhandled.append(context))

        def interrupted():
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise AssertionError("response never released")
            raise OSError(" ".join(SECRETS))

        factory = serve(monkeypatch, connection(getresponse=interrupted))
        async with AsyncBrokerEngine(environment="paper") as engine:
            register(engine, outputs)
            task = asyncio.create_task(engine.fetch_ticker("kiwoom", "005930"))
            try:
                await asyncio.wait_for(started.wait(), 3)
                task.cancel()
                with pytest.raises(asyncio.CancelledError) as cancelled:
                    await task
                capture_error(outputs, cancelled.value)
                outputs.append(repr((task, engine, engine.status("kiwoom"))))
            finally:
                release.set()
        assert factory.call_count == 1 and not engine._pending
        assert not unhandled

    asyncio.run(scenario())
