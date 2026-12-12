"""Offline tests for daily (1d) candle request planning (ADR 0019).

No network, socket, DNS, credential or broker call is made.
"""

import json

import pytest

from ktradelink._candle_plan import (
    LS_DAILY_CANDLE_MAX_LIMIT,
    DailyCandleRequestPlan,
    plan_daily_candle_request,
)
from ktradelink._request_plan import QuotePlanUnavailable


def test_kiwoom_ka10081_daily_plan_live_and_paper():
    for env, origin in (("live", "https://api.kiwoom.com"),
                        ("paper", "https://mockapi.kiwoom.com")):
        plan = plan_daily_candle_request(
            "kiwoom", "005930", environment=env, adjustment="adjusted", until="2026-11-05",
        )
        assert type(plan) is DailyCandleRequestPlan
        assert (plan.broker, plan.environment, plan.origin, plan.path) == (
            "kiwoom", env, origin, "/api/dostk/chart",
        )
        assert plan.transport_implemented is False
        assert dict(plan.public_headers)["api-id"] == "ka10081"
        assert json.loads(plan.json_body) == {
            "stk_cd": "005930", "base_dt": "20261105", "upd_stkpc_tp": "1",
        }


def test_kiwoom_rejects_raw_since_and_limit():
    with pytest.raises(QuotePlanUnavailable):
        plan_daily_candle_request(
            "kiwoom", "005930", environment="live", adjustment="raw", until="2026-11-05",
        )
    with pytest.raises(QuotePlanUnavailable):
        plan_daily_candle_request(
            "kiwoom", "005930", environment="live", adjustment="adjusted",
            since="2026-10-01", until="2026-11-05",
        )
    with pytest.raises(QuotePlanUnavailable):
        plan_daily_candle_request(
            "kiwoom", "005930", environment="live", adjustment="adjusted",
            until="2026-11-05", limit=50,
        )


@pytest.mark.parametrize("adjustment,expected_sujung", [("adjusted", "Y"), ("raw", "N")])
def test_ls_t8451_daily_plan(adjustment, expected_sujung):
    plan = plan_daily_candle_request(
        "ls", "005930", environment="live", adjustment=adjustment,
        since="2026-10-01", until="2026-11-05", limit=100,
    )
    assert plan.origin == "https://openapi.ls-sec.co.kr:8080"
    assert plan.path == "/stock/chart"
    headers = dict(plan.public_headers)
    assert (headers["tr_cd"], headers["tr_cont"], headers["tr_cont_key"]) == ("t8451", "N", "")
    assert json.loads(plan.json_body) == {
        "t8451InBlock": {
            "shcode": "005930",
            "gubun": "2",
            "qrycnt": "100",
            "sdate": "20261001",
            "edate": "20261105",
            "cts_date": "",
            "comp_yn": "N",
            "sujung": expected_sujung,
            "exchgubun": "K",
        }
    }


def test_ls_defaults_limit_to_500_and_rejects_invalid_limits_or_missing_since():
    plan = plan_daily_candle_request(
        "ls", "005930", environment="live", adjustment="adjusted",
        since="2026-10-01", until="2026-11-05",
    )
    assert plan.limit == LS_DAILY_CANDLE_MAX_LIMIT
    assert json.loads(plan.json_body)["t8451InBlock"]["qrycnt"] == "500"

    for bad_limit in (0, -1, 501, True, "100"):
        with pytest.raises(QuotePlanUnavailable):
            plan_daily_candle_request(
                "ls", "005930", environment="live", adjustment="adjusted",
                since="2026-10-01", until="2026-11-05", limit=bad_limit,
            )
    with pytest.raises(QuotePlanUnavailable):
        plan_daily_candle_request(
            "ls", "005930", environment="live", adjustment="adjusted", until="2026-11-05",
        )


@pytest.mark.parametrize("adjustment,expected_code", [("adjusted", "1"), ("raw", "0")])
def test_db_chartday_daily_plan_accepts_alphanumeric_symbol(adjustment, expected_code):
    plan = plan_daily_candle_request(
        "db", "0000D0", environment="live", adjustment=adjustment,
        since="2026-10-01", until="2026-11-05",
    )
    assert plan.origin == "https://openapi.dbsec.co.kr:8443"
    assert plan.path == "/api/v1/quote/kr-chart/day"
    assert dict(plan.public_headers)["cont_yn"] == "N"
    assert json.loads(plan.json_body) == {
        "In": {
            "InputCondMrktDivCode": "J",
            "InputIscd1": "0000D0",
            "InputDate1": "20261001",
            "InputDate2": "20261105",
            "InputOrgAdjPrc": expected_code,
        }
    }


def test_db_rejects_missing_since_and_limit():
    with pytest.raises(QuotePlanUnavailable):
        plan_daily_candle_request(
            "db", "005930", environment="live", adjustment="adjusted", until="2026-11-05",
        )
    with pytest.raises(QuotePlanUnavailable):
        plan_daily_candle_request(
            "db", "005930", environment="live", adjustment="adjusted",
            since="2026-10-01", until="2026-11-05", limit=100,
        )


@pytest.mark.parametrize("broker", ["kis", "toss", "meritz"])
def test_blocked_brokers_fail_closed(broker):
    with pytest.raises(QuotePlanUnavailable):
        plan_daily_candle_request(
            broker, "005930", environment="live", adjustment="adjusted",
            since="2026-10-01", until="2026-11-05",
        )


@pytest.mark.parametrize("kwargs", [
    {"timeframe": "1m"},
    {"timeframe": "1w"},
    {"venue": "NXT"},
    {"venue": "BROKER_COMPOSITE"},
    {"session": "extended"},
    {"adjustment": "unadjusted"},
    {"until": "20261105"},
    {"until": "2026-02-30"},
    {"since": "2026-W44-3"},
    {"since": "0002-01-03"},
    {"since": "1970-01-01"},
    {"since": "1970-01-01", "until": "1970-01-01"},
    {"since": "2026-11-06", "until": "2026-11-05"},
])
def test_invalid_contract_arguments_fail_closed(kwargs):
    params = {
        "environment": "live",
        "adjustment": "adjusted",
        "since": "2026-10-01",
        "until": "2026-11-05",
        **kwargs,
    }
    with pytest.raises(QuotePlanUnavailable):
        plan_daily_candle_request("ls", "005930", **params)


def test_first_representable_date_can_be_requested_as_a_single_day():
    plan = plan_daily_candle_request(
        "db", "005930", environment="live", adjustment="raw",
        since="1970-01-02", until="1970-01-02",
    )
    body = json.loads(plan.json_body)["In"]
    assert body["InputDate1"] == body["InputDate2"] == "19700102"
