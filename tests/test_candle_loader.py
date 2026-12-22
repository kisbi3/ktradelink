"""Pure-Python tests for the native daily candle loader seam (ADR 0020)."""

import sys
from dataclasses import replace
from decimal import Decimal
from types import ModuleType

import pytest

from ktradelink import _native
from ktradelink._candle_plan import decode_offline_daily_candle_response, plan_daily_candle_request
from ktradelink._request_plan import OfflineResponseRejected, QuotePlanUnavailable
from ktradelink.models import Candle
from ktradelink.models.candle import _session_anchor


def _sample_candle(broker: str = "db", symbol: str = "005930") -> Candle:
    return Candle(
        symbol=symbol,
        venue="KRX",
        broker=broker,
        timeframe="1d",
        timestamp=_session_anchor("2026-09-01"),
        session_date="2026-09-01",
        open=Decimal("54000"),
        high=Decimal("55100"),
        low=Decimal("53900"),
        close=Decimal("54900"),
        volume=6_100_000,
        adjustment="adjusted",
        session="regular",
    )


def test_stale_native_cannot_publish_kiwoom_saturation_offline(monkeypatch):
    bar = replace(_sample_candle("kiwoom"), volume=4_294_967_295)
    module = ModuleType("_ktradelink_native")
    module.CONTRACT_VERSION = _native._CONTRACT_VERSION
    module._decode_daily_candles_candidate = lambda *args: (bar,)
    module._decode_kiwoom_regular_daily_candidate = lambda *args: (bar,)
    monkeypatch.setitem(sys.modules, "_ktradelink_native", module)
    with pytest.raises(_native.NativeCoreUnavailable, match="volume decoder"):
        _native.decode_daily_candles_candidate("kiwoom", "005930", "KRX", "adjusted", "{}")
    with pytest.raises(_native.NativeCoreUnavailable, match="volume decoder"):
        _native.decode_kiwoom_regular_daily_candidate("005930", "KRX", "adjusted", "{}")


def test_loader_rejects_old_contract_version_2(monkeypatch):
    module = ModuleType("_ktradelink_native")
    module.CONTRACT_VERSION = 2  # pre-candle contract
    monkeypatch.setitem(sys.modules, "_ktradelink_native", module)
    with pytest.raises(_native.NativeCoreUnavailable):
        _native.decode_daily_candles_candidate("db", "005930", "KRX", "adjusted", "{}")


def test_decode_offline_daily_candle_response_validates_plan_and_status(monkeypatch):
    bar = _sample_candle()
    module = ModuleType("_ktradelink_native")
    module.CONTRACT_VERSION = _native._CONTRACT_VERSION
    module._decode_daily_candles_candidate = lambda *args: (bar,)
    monkeypatch.setitem(sys.modules, "_ktradelink_native", module)

    plan = plan_daily_candle_request(
        "db", "005930", environment="live", adjustment="adjusted",
        since="2026-09-01", until="2026-09-02",
    )
    assert decode_offline_daily_candle_response(plan, http_status=200, json_text="{}") == (bar,)

    with pytest.raises(OfflineResponseRejected):
        decode_offline_daily_candle_response(plan, http_status=500, json_text="{}")
    with pytest.raises(QuotePlanUnavailable):
        decode_offline_daily_candle_response("not-a-plan", http_status=200, json_text="{}")


def _db_plan():
    return plan_daily_candle_request(
        "db", "005930", environment="live", adjustment="adjusted",
        since="2026-09-01", until="2026-09-02",
    )


@pytest.mark.parametrize("change", [
    {"broker": "ls"}, {"symbol": "000660"}, {"venue": "NXT"}, {"adjustment": "raw"},
])
def test_even_a_later_mislabeled_candle_rejects_the_whole_page(change, monkeypatch):
    first = _sample_candle()
    second = replace(first, session_date="2026-09-02", timestamp=_session_anchor("2026-09-02"),
                     **change)
    monkeypatch.setattr(_native, "decode_daily_candles_candidate", lambda *a: (first, second))
    with pytest.raises(OfflineResponseRejected, match="request context") as caught:
        decode_offline_daily_candle_response(_db_plan(), http_status=200, json_text="{}")
    assert first.symbol not in str(caught.value) and second.symbol not in str(caught.value)


@pytest.mark.parametrize("duplicate", [True, False])
def test_non_increasing_native_result_is_never_repaired(duplicate, monkeypatch):
    first = _sample_candle()
    second = replace(first, session_date="2026-09-02", timestamp=_session_anchor("2026-09-02"))
    result = (first, first) if duplicate else (second, first)
    monkeypatch.setattr(_native, "decode_daily_candles_candidate", lambda *a: result)
    with pytest.raises(OfflineResponseRejected, match="strictly increasing"):
        decode_offline_daily_candle_response(_db_plan(), http_status=200, json_text="{}")


def test_rejects_tampered_plan_or_bad_envelope_before_native(monkeypatch):
    def forbidden(*args):
        pytest.fail("decoder should not run")

    monkeypatch.setattr(_native, "decode_daily_candles_candidate", forbidden)
    plan = _db_plan()
    for change in ({"since": "2026-08-31"}, {"until": "2026-09-03"}, {"adjustment": "raw"},
                   {"json_body": "{}"}, {"origin": "https://example.invalid"}):
        with pytest.raises(QuotePlanUnavailable):
            decode_offline_daily_candle_response(replace(plan, **change), http_status=200,
                                                 json_text="{}")
    for status, data in ((True, "{}"), (200.0, "{}"), (204, "{}"), (200, b"{}")):
        with pytest.raises(OfflineResponseRejected):
            decode_offline_daily_candle_response(plan, http_status=status, json_text=data)
