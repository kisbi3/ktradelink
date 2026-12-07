"""Pure-Python tests for the native daily candle loader seam (ADR 0020)."""

import sys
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
