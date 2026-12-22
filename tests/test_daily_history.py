"""Synthetic ka11081 request windows and page coverage. No native extension needed."""

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from ktradelink import DeliveryState, IncompleteMarketData, ResponseSchemaError
from ktradelink._daily_history import plan_regular_daily, select_daily
from ktradelink._request_plan import QuotePlanUnavailable
from ktradelink.models import Candle
from ktradelink.models.candle import _session_anchor

MON = _session_anchor("2026-11-02")
TUE = _session_anchor("2026-11-03")
WED = _session_anchor("2026-11-04")
THU = _session_anchor("2026-11-05")


def plan(**changes):
    args = dict(broker="kiwoom", venue="KRX", environment="paper", symbol="005930",
                since_ms=MON, until_ms=THU, limit=None)
    return plan_regular_daily(**(args | changes))


def bar(day):
    return Candle("005930", "KRX", "kiwoom", "1d", _session_anchor(day), day,
                  Decimal("11"), Decimal("12"), Decimal("9"), Decimal("11.0001"),
                  0, "adjusted", "regular")


PAGE = tuple(map(bar, ("2026-10-30", "2026-11-02", "2026-11-03", "2026-11-04")))


@pytest.mark.parametrize("changes", [
    {"broker": "db"}, {"venue": "BROKER_COMPOSITE"}, {"symbol": "00001a"},
    {"environment": "mock"}, {"since_ms": True}, {"since_ms": -1}, {"until_ms": 10**100},
    {"limit": 0}, {"limit": 1.0}, {"since_ms": None}, {"until_ms": None},
    {"since_ms": THU}, {"until_ms": MON - 1},
])
def test_invalid_or_undocumented_request(changes):
    with pytest.raises(QuotePlanUnavailable):
        plan(**changes)


@pytest.mark.parametrize(("start", "end", "first", "last"), [
    (MON, WED, "2026-11-02", "2026-11-03"),
    (MON + 1, WED + 1, "2026-11-03", "2026-11-04"),
    (MON - 1, MON + 1, "2026-11-02", "2026-11-02"),
    (0, 54_000_001, "1970-01-02", "1970-01-02"),
    (_session_anchor("2024-02-29"), _session_anchor("2024-03-01"), "2024-02-29", "2024-02-29"),
    # Seoul's spring and autumn DST transitions. Adding 24h would be incorrect.
    (_session_anchor("1988-05-08"), _session_anchor("1988-05-09"), "1988-05-08", "1988-05-08"),
    (_session_anchor("1988-10-09"), _session_anchor("1988-10-10"), "1988-10-09", "1988-10-09"),
])
def test_only_seoul_midnights_inside_half_open_window(start, end, first, last):
    request = plan(since_ms=start, until_ms=end)
    assert request.first_day == date.fromisoformat(first)
    assert request.last_day == date.fromisoformat(last)
    assert json.loads(request.json_body) == {
        "base_dt": last.replace("-", ""), "stk_cd": "005930", "upd_stkpc_tp": "1",
    }


def test_window_without_midnight_needs_no_page():
    assert plan(since_ms=MON + 1, until_ms=TUE) is None
    assert plan(since_ms=0, until_ms=54_000_000) is None


def test_limit_is_a_local_cap_from_the_start_and_never_moves_the_adjustment_anchor():
    assert plan(limit=1).json_body == plan().json_body
    assert select_daily(plan(), PAGE) == PAGE[1:]
    assert select_daily(plan(limit=10**100), PAGE) == PAGE[1:]
    assert select_daily(plan(limit=1), PAGE) == PAGE[1:2]
    assert select_daily(plan(limit=1), PAGE[1:2]) == PAGE[1:2]
    assert select_daily(plan(since_ms=MON + 1), PAGE) == PAGE[2:]


@pytest.mark.parametrize(("request_args", "page"), [
    ({}, ()), ({}, PAGE[1:3]), ({}, PAGE[2:]), ({"limit": 1}, PAGE[2:]),
    ({"limit": 2}, PAGE[1:2] + PAGE[3:]), ({"since_ms": 0, "limit": 2}, PAGE),
    ({"since_ms": _session_anchor("2026-10-30")}, (PAGE[0], *PAGE[2:])),
])
def test_fail_closed_when_date_coverage_is_unknown(request_args, page):
    with pytest.raises(IncompleteMarketData) as caught:
        select_daily(plan(**request_args), page)
    assert caught.value.delivery is DeliveryState.RESPONSE_RECEIVED
    assert caught.value.stage == "quote"


@pytest.mark.parametrize("page", [
    list(PAGE), (None,), PAGE[::-1], PAGE + PAGE[-1:], PAGE + (bar("2026-11-05"),),
    (replace(PAGE[0], symbol="000660"), *PAGE[1:]),
    (*PAGE[:3], replace(PAGE[3], broker="ls")),
    (*PAGE[:3], replace(PAGE[3], venue="NXT")),
    (*PAGE[:3], replace(PAGE[3], adjustment="raw")),
    (*PAGE[:3], replace(PAGE[3], complete=True)),
    (*PAGE[:3], replace(PAGE[3], info={"extra": "unexpected"})),
    (*PAGE[:3], replace(PAGE[3], volume=None)),
])
def test_whole_page_contract_checked_before_trimming(page):
    with pytest.raises(ResponseSchemaError):
        select_daily(plan(limit=1), page)


def test_bounds_with_closed_dates_use_first_required_label_and_original_base():
    start = _session_anchor("2026-10-30")
    assert select_daily(plan(since_ms=start), PAGE) == PAGE
    assert select_daily(plan(since_ms=start, limit=2), PAGE) == PAGE[:2]
    assert select_daily(plan(since_ms=start + 1, limit=2), PAGE) == PAGE[1:3]
    assert plan(since_ms=start + 1, until_ms=MON) is None
    assert select_daily(plan(since_ms=start + 1, until_ms=MON + 1), PAGE[:2]) == PAGE[1:2]
    request = plan(since_ms=start, until_ms=MON)
    assert json.loads(request.json_body)["base_dt"] == "20261101"
    assert select_daily(request, PAGE[:1]) == PAGE[:1]


@pytest.mark.parametrize(("first", "last"), [
    ("2020-08-14", "2020-08-18"), ("2021-10-08", "2021-10-12"),
    ("2022-12-29", "2023-01-02"), ("2023-09-27", "2023-10-04"),
    ("2023-12-28", "2024-01-02"), ("2024-09-13", "2024-09-19"),
    ("2025-01-24", "2025-01-31"), ("2025-10-02", "2025-10-10"),
    ("2026-07-16", "2026-07-20"), ("2026-09-23", "2026-09-28"),
    ("2026-12-30", "2027-01-04"), ("2027-02-05", "2027-02-10"),
    ("2027-09-13", "2027-09-17"), ("2027-12-24", "2027-12-28"),
])
def test_closed_gap_not_a_missing_session(first, last):
    start, end = _session_anchor(first), _session_anchor(last)
    assert plan(since_ms=start + 1, until_ms=end) is None
    request = plan(since_ms=start, until_ms=end + 1)
    pair = (bar(first), bar(last))
    assert select_daily(request, pair) == pair
    with pytest.raises(IncompleteMarketData):
        select_daily(request, pair[1:])


@pytest.mark.parametrize("missing", ["2019-12-28", "2025-07-17", "2026-09-28", "2027-01-04", "2028-01-02"])
def test_no_extrapolation_and_no_assumption_about_suspensions(missing):
    start = _session_anchor(missing)
    request = plan(since_ms=start, until_ms=start + 1)
    assert request is not None
    with pytest.raises(IncompleteMarketData):
        select_daily(request, ())


def test_unexpected_bar_on_closure_rejected_even_before_since_or_after_cap():
    with pytest.raises(ResponseSchemaError, match="daily_bar_on_closure"):
        select_daily(plan(limit=1), (bar("2026-07-17"), *PAGE))
    with pytest.raises(ResponseSchemaError, match="daily_bar_on_closure"):
        select_daily(plan(since_ms=PAGE[0].timestamp, limit=1),
                     (PAGE[0], bar("2026-10-31"), *PAGE[1:]))
