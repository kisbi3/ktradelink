"""Test released wheel inputs and an optional standalone native source rebuild."""

import argparse
import os
import subprocess
import sys
import tarfile
import tempfile
import venv
from pathlib import Path

ENGINE_CHECK = '''
import ktradelink
from ktradelink.engine import BrokerEngine
with BrokerEngine(environment="paper") as engine:
    engine.add_broker("kiwoom", credentials=ktradelink.Credentials("SYNTHETIC", "SYNTHETIC"))
    assert engine.brokers == ("kiwoom",)
    try:
        engine.fetch_ticker("kiwoom", "005930")
    except ktradelink.NetworkDisabled:
        pass
    else:
        raise AssertionError("engine requires explicit network opt-in")
assert engine.closed and not engine.brokers
print("Isolated SDK -> paper engine default-off and cleanup passed")
'''

MISSING_CHECK = ENGINE_CHECK + '''
import ktradelink
from decimal import Decimal
from ktradelink._public_client import _book_decoder_preflight, _daily_decoder_preflight
assert not _daily_decoder_preflight()
assert not _book_decoder_preflight("kis")
assert not _book_decoder_preflight("kiwoom")
from ktradelink._offline_session import (
    CredentialScope,
    FailureKind,
    FakeCredentialProvider,
    FakeResponse,
    FakeTransport,
    FixtureOutcome,
    OfflineSessionError,
    execute_offline_quote,
)
from ktradelink.models import Ticker
from ktradelink import simulation
fixture = Ticker("005930", "KRX", "meritz", Decimal("10.0200"))
with simulation.connect("meritz", frames=(simulation.Frame(tickers=(fixture,)),)) as replay:
    assert not replay.network_enabled and replay.environment == "simulation"
    assert replay.fetch_ticker("005930").last.as_tuple() == fixture.last.as_tuple()
from ktradelink._native import NativeCoreUnavailable, build_ticker, decode_ticker_candidate
from ktradelink._request_plan import (
    authentication_requirements, decode_offline_quote_response, plan_ticker_request
)
from ktradelink._credential_runtime import (
    CredentialIdentity, CredentialPair, InMemoryCredentialProvider,
)
from ktradelink._https_transport import (
    HttpsTransport, TransportError, TransportFailure, build_token_request,
)
identity = CredentialIdentity("kiwoom", "live", "wheel-smoke")
p = InMemoryCredentialProvider()
p.put(identity, CredentialPair("SYNTHETIC_KEY", "SYNTHETIC_SECRET"))
req = build_token_request(identity, p)
assert "SYNTHETIC_SECRET" not in repr(req)
try:
    HttpsTransport().send(req)
except TransportError as exc:
    assert exc.kind is TransportFailure.NOT_ENABLED
else:
    raise AssertionError("network-enabled default on installed wheel")
assert Ticker("005930", "KRX", "synthetic", Decimal(0)).last == 0
plan = plan_ticker_request("kis", "005930", venue="KRX", environment="live")
assert plan.method == "GET" and plan.transport_implemented is False
assert authentication_requirements("kis", environment="live").token_exchange_implemented is False
try:
    decode_offline_quote_response(plan, http_status=200, json_text="{}")
except NativeCoreUnavailable:
    pass
else:
    raise AssertionError("offline native decoder unexpectedly available")
scope = CredentialScope("kis", "live", 0)
provider = FakeCredentialProvider()
lease = provider.issue(scope, now_ms=0, lifetime_ms=100)
transport = FakeTransport((FakeResponse(plan, lease, 200, "{}", FixtureOutcome.SUCCESS),))
try:
    execute_offline_quote(plan, scope, provider, transport, now_ms=1)
except OfflineSessionError as exc:
    assert exc.kind is FailureKind.NATIVE_UNAVAILABLE
else:
    raise AssertionError("fake session silently replaced missing Rust decoder")
for operation in (
    lambda: build_ticker("005930", "KRX", "synthetic"),
    lambda: decode_ticker_candidate("kis", "005930", "KRX", "{}"),
):
    try:
        operation()
    except NativeCoreUnavailable:
        pass
    else:
        raise AssertionError("native extension unexpectedly present in fresh venv")
'''

INSTALLED_CHECK = ENGINE_CHECK + '''
import json
import sys
from decimal import Decimal
from importlib.metadata import requires, version
from pathlib import Path
import _ktradelink_native
import ktradelink
dependencies = requires("ktradelink-native") or []
assert ["".join(d.split()) for d in dependencies] == ["ktradelink==" + version("ktradelink")], dependencies
from ktradelink._public_client import _book_decoder_preflight, _daily_decoder_preflight
from ktradelink._daily_history import plan_regular_daily
from ktradelink._daily_replay import OfflineDailyPage, replay_daily_pages
from ktradelink._native import build_ticker, core_version, decode_ticker_candidate
from ktradelink.models.candle import _session_anchor
from ktradelink._request_plan import decode_offline_quote_response, plan_ticker_request
from ktradelink._offline_session import (
    CredentialScope,
    FailureKind,
    FakeCredentialProvider,
    FakeResponse,
    FakeTransport,
    FixtureOutcome,
    OfflineSessionError,
    execute_offline_quote,
)
from ktradelink.models import Ticker
from ktradelink._credential_runtime import (
    CredentialIdentity, CredentialPair, InMemoryCredentialProvider,
)
from ktradelink._https_transport import (
    HttpsTransport, TransportError, TransportFailure, build_token_request,
)
identity = CredentialIdentity("kiwoom", "live", "wheel-smoke")
p = InMemoryCredentialProvider()
p.put(identity, CredentialPair("SYNTHETIC_KEY", "SYNTHETIC_SECRET"))
req = build_token_request(identity, p)
assert "SYNTHETIC_SECRET" not in repr(req)
try:
    HttpsTransport().send(req)
except TransportError as exc:
    assert exc.kind is TransportFailure.NOT_ENABLED
else:
    raise AssertionError("network-enabled default on installed wheel")
root = Path(sys.prefix).resolve()
for module in (ktradelink, _ktradelink_native):
    assert Path(module.__file__).resolve().is_relative_to(root), module.__file__
text = "9007199254740993.123456789012345678900"
result = build_ticker("005930", "KRX", "synthetic", last=text, volume=0)
assert type(result) is Ticker
assert result.last.as_tuple() == Decimal(text).as_tuple()
assert result.volume == 0 and result.timestamp is None
assert result.info == {} and core_version() == "0.1.0"
examples = {
    "kis": '{"output":{"stck_prpr":"72000","acml_vol":"0"}}',
    "kiwoom": '{"cur_prc":"72000","trde_qty":"0"}',
    "ls": '{"rsp_cd":"00000","t1102OutBlock":{"shcode":"005930","price":72000,"volume":0}}',
    "db": '{"rsp_cd":"00000","Out":{"Prpr":"72000"}}',
    "toss": '{"result":[{"symbol":"005930","currency":"KRW","lastPrice":"72000"}]}',
    "meritz": '{"rsp_cd":"0000","data":{"shrn_iscd":"005930","stck_prpr":"72000","acml_vol":"0"}}',
}
for broker, payload in examples.items():
    from ktradelink import simulation
    with simulation.connect(broker) as replay:
        ticker = replay.fetch_ticker("005930")
        assert type(ticker) is Ticker and ticker.broker == broker
        assert ticker.info["ktradelink_environment"] == "simulation"
    quote = decode_ticker_candidate(broker, "005930", "KRX", payload)
    assert type(quote) is Ticker and quote.last == Decimal("72000")
    assert quote.broker == broker and quote.info == {}
    plan = plan_ticker_request(broker, "005930", venue="KRX", environment="live")
    new_quote = decode_offline_quote_response(plan, http_status=200, json_text=payload)
    assert type(new_quote) is Ticker and new_quote == quote
    assert plan.transport_implemented is False
    scope = CredentialScope(broker, "live", 0)
    provider = FakeCredentialProvider()
    lease = provider.issue(scope, now_ms=0, lifetime_ms=100)
    response = FakeResponse(plan, lease, 200, payload, FixtureOutcome.SUCCESS)
    transport = FakeTransport((response,))
    session_quote = execute_offline_quote(plan, scope, provider, transport, now_ms=1)
    assert type(session_quote) is Ticker and session_quote == quote
    assert transport.calls == 1
assert (Path(ktradelink.__file__).parent / "py.typed").is_file()
for broker in ("kis", "kiwoom"):
    assert _book_decoder_preflight(broker)
assert _daily_decoder_preflight()
daily = plan_regular_daily(
    "kiwoom", "005930", venue="KRX", environment="paper", limit=None,
    since_ms=_session_anchor("2026-10-30"), until_ms=_session_anchor("2026-11-03"),
)
def daily_body(day):
    bar = dict(dt=day, open_pric="10", high_pric="11", low_pric="9",
               cur_prc="10.0100", trde_qty="0")
    return json.dumps(dict(return_code=0, stk_cd="005930", result_list=[bar])).encode()

bars = replay_daily_pages(daily, (
    OfflineDailyPage(daily, "N", "", 200, "ka11081", daily_body("20261102"), "Y", "fixture"),
    OfflineDailyPage(daily, "Y", "fixture", 200, "ka11081", daily_body("20261030")),
))
assert [b.session_date for b in bars] == ["2026-10-30", "2026-11-02"]
assert str(bars[0].close) == "10.0100" and bars[0].volume == 0
from ktradelink._markets import markets_ready, plan_markets
from ktradelink._native import decode_daily_candles_candidate
from ktradelink._source_days import decode_source_days

assert markets_ready(plan_markets("toss", "live", "KOSPI"))
assert _book_decoder_preflight("db") and _book_decoder_preflight("toss")
assert decode_source_days("meritz", "005930", venue="KRX", selector="1", http_status=200,
                          payload='{"rsp_cd":"0000","data":[]}') == ()
for summary in (None, [{"shcode": "000660"}]):
    malformed = json.dumps(dict(rsp_cd="00000", t8451OutBlock=summary, t8451OutBlock1=[]))
    try:
        decode_daily_candles_candidate("ls", "005930", "KRX", "raw", malformed)
    except ValueError as exc:
        assert str(exc) == "t8451OutBlock: InvalidEnvelope"
    else:
        raise AssertionError("incompatible LS summary validation")
print("Isolated native wheel -> listings, depth, source days and LS rejection passed")
print("Isolated native wheel -> two-page KRX weekend replay passed")
print("Isolated native wheel -> Kiwoom regular daily preflight passed")
print("Isolated native wheel -> KIS and Kiwoom order-book preflight: passed")
print("Isolated native wheel -> six offline decoder candidates -> existing Ticker: passed")
print("Isolated fake auth/transport -> six Rust decoders -> existing Ticker: passed")
'''


def only_wheel(directory: Path) -> Path:
    paths = list(directory.glob("*.whl"))
    if len(paths) != 1:
        raise ValueError(f"Expected exactly one wheel in {directory}")
    return paths[0].resolve()


def rebuild_native(directory: Path, root: Path) -> Path:
    """Use only the local sdist, installed build tools and cached Cargo dependencies."""
    archives = list(directory.glob("ktradelink_native-*.tar.gz"))
    if len(archives) != 1:
        raise ValueError("Expected exactly one native sdist")
    source = root / "source"
    with tarfile.open(archives[0], "r:gz") as archive:
        archive.extractall(source, filter="data")
    project, = source.iterdir()
    for path in (
        "Cargo.lock", "Cargo.toml", "bindings/python/Cargo.toml", "pyproject.toml",
        "crates/ktradelink-core/Cargo.toml", "crates/ktradelink-decoders/Cargo.toml",
    ):
        if not (project / path).is_file():
            raise ValueError(f"Incomplete native sdist, missing {path}")
    wheel_dir = root / "rebuilt"
    env = dict(os.environ, CARGO_NET_OFFLINE="true", PIP_NO_INDEX="1")
    for key in ("PYTHONPATH", "CARGO_TARGET_DIR", "PYO3_PYTHON"):
        env.pop(key, None)
    subprocess.run(
        [sys.executable, "-I", "-m", "build", "--no-isolation", "--wheel",
         "--outdir", str(wheel_dir), str(project)],
        cwd=root, env=env, check=True,
    )
    return only_wheel(wheel_dir)


def check_install(sdk: Path, native: Path, root: Path) -> None:
    env = root / "venv"
    venv.EnvBuilder(with_pip=True).create(env)
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    pip = [str(python), "-I", "-m", "pip", "--disable-pip-version-check"]
    subprocess.run([*pip, "install", str(sdk)], check=True, cwd=root)
    subprocess.run([*pip, "check"], check=True, cwd=root)
    subprocess.run([str(python), "-I", "-c", MISSING_CHECK], check=True, cwd=root)
    subprocess.run([*pip, "install", "--no-index", str(native)], check=True, cwd=root)
    subprocess.run([*pip, "check"], check=True, cwd=root)
    subprocess.run([str(python), "-I", "-c", INSTALLED_CHECK], check=True, cwd=root)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-dist", type=Path, required=True)
    parser.add_argument("--native-dist", type=Path, required=True)
    parser.add_argument("--native-sdist", type=Path)
    args = parser.parse_args()
    sdk = only_wheel(args.python_dist)
    native = only_wheel(args.native_dist)
    with tempfile.TemporaryDirectory(prefix="ktl-native-install-") as temp:
        check_install(sdk, native, Path(temp))
    if args.native_sdist:
        with tempfile.TemporaryDirectory(prefix="ktl-sdist-") as temp:
            root = Path(temp)
            check_install(sdk, rebuild_native(args.native_sdist, root), root)


if __name__ == "__main__":
    main()
