"""Exercise daily plans through the installed Rust extension on synthetic JSON."""

import json
from datetime import date, timedelta
from decimal import Decimal

import pytest

from ktradelink._candle_plan import decode_offline_daily_candle_response, plan_daily_candle_request
from ktradelink._request_plan import OfflineResponseRejected
from ktradelink.models import Candle

BROKERS = ("kiwoom", "ls", "db")
PRICE = "9007199254740993.123456789012345678900"


def plan_for(broker, **options):
    params = dict(environment="live", adjustment="adjusted", until="2026-10-29")
    if broker != "kiwoom":
        params["since"] = "2026-10-28"
    params.update(options)
    return plan_daily_candle_request(broker, "0000D0" if broker == "db" else "005930", **params)


def page(broker, dates):
    if broker == "kiwoom":
        return {"return_code": 0, "stk_dt_pole_chart_qry": [
            dict(dt=day, open_pric=PRICE, high_pric=PRICE, low_pric="1", cur_prc=PRICE,
                 trde_qty="0") for day in dates
        ]}
    if broker == "ls":
        return {"rsp_cd": "00000", "t8451OutBlock": {"shcode": "005930"}, "t8451OutBlock1": [
            dict(date=day, open=PRICE, high=PRICE, low=1, close=PRICE, jdiff_vol=0)
            for day in dates
        ]}
    return {"rsp_cd": "00000", "Out": [
        dict(Date=day, Oprc=PRICE, Hprc=PRICE, Lprc="1", Prpr=PRICE) for day in dates
    ]}


def decode(plan, data):
    return decode_offline_daily_candle_response(plan, http_status=200, json_text=json.dumps(data))


@pytest.mark.parametrize(("broker", "options"), [
    ("kiwoom", {}), ("kiwoom", {"environment": "paper"}),
    ("ls", {"adjustment": "raw", "limit": 2}), ("ls", {}),
    ("db", {"adjustment": "raw"}), ("db", {}),
])
def test_real_decoder_preserves_provenance_precision_and_seoul_anchor(broker, options):
    plan = plan_for(broker, **options)
    bars = decode(plan, page(broker, ["20261029", "20261028"]))
    assert type(bars) is tuple and all(type(bar) is Candle for bar in bars)
    assert [bar.session_date for bar in bars] == ["2026-10-28", "2026-10-29"]
    assert [bar.timestamp for bar in bars] == [1_793_113_200_000, 1_793_199_600_000]
    for bar in bars:
        assert (bar.broker, bar.symbol, bar.venue) == (broker, plan.symbol, "KRX")
        assert (bar.timeframe, bar.session, bar.adjustment) == ("1d", "regular", plan.adjustment)
        assert bar.open.as_tuple() == bar.high.as_tuple() == bar.close.as_tuple() == (
            Decimal(PRICE).as_tuple()
        )
        assert bar.low == Decimal(1)
        assert bar.volume == (None if broker == "db" else 0)
        assert bar.complete is bar.source_timestamp is bar.retrieved_at is None
        assert bar.info == {}


@pytest.mark.parametrize("broker", BROKERS)
def test_empty_page_and_single_boundary_day(broker):
    plan = plan_for(broker, until="2026-10-28")
    assert decode(plan, page(broker, [])) == ()
    bar, = decode(plan, page(broker, ["20261028"]))
    assert bar.session_date == "2026-10-28"


@pytest.mark.parametrize(("broker", "outside"), [
    ("kiwoom", "20261030"), ("ls", "20261030"), ("db", "20261030"),
    ("ls", "20261027"), ("db", "20261027"),
])
def test_out_of_window_row_rejects_entire_page(broker, outside):
    with pytest.raises(OfflineResponseRejected, match="outside requested date range"):
        decode(plan_for(broker), page(broker, ["20261028", outside]))


def test_kiwoom_has_no_implicit_lower_bound():
    bars = decode(plan_for("kiwoom"), page("kiwoom", ["20261029", "19700102"]))
    assert bars[0].timestamp == 54_000_000


def test_ls_limit_applies_to_the_whole_decoded_page():
    with pytest.raises(OfflineResponseRejected, match="exceeds requested limit"):
        decode(plan_for("ls", limit=1), page("ls", ["20261029", "20261028"]))


def test_ls_default_limit_is_enforced_without_silent_truncation():
    start = date(2024, 1, 1)
    dates = [(start + timedelta(days=i)).strftime("%Y%m%d") for i in range(501)]
    plan = plan_for("ls", since=start.isoformat())
    assert len(decode(plan, page("ls", dates[:500]))) == 500
    with pytest.raises(OfflineResponseRejected, match="exceeds requested limit"):
        decode(plan, page("ls", dates))


@pytest.mark.parametrize("broker", BROKERS)
@pytest.mark.parametrize("days", [["20261028", "20261028"], ["19700101"], ["20260229"]])
def test_duplicate_pre_epoch_and_invalid_dates_fail_in_rust(broker, days):
    with pytest.raises(ValueError, match="CoreValidation|InvalidField"):
        decode(plan_for(broker), page(broker, days))


@pytest.mark.parametrize("broker", BROKERS)
def test_root_status_is_required_even_for_empty_arrays(broker):
    data = page(broker, [])
    del data["return_code" if broker == "kiwoom" else "rsp_cd"]
    with pytest.raises(ValueError, match="MissingRequired"):
        decode(plan_for(broker), data)


@pytest.mark.parametrize("summary", [None, [{"shcode": "000660"}], {"shcode": "000660"}])
def test_ls_rejects_malformed_summary_or_mismatched_symbol(summary):
    data = page("ls", ["20261028"])
    data["t8451OutBlock"] = summary
    with pytest.raises(ValueError, match="InvalidEnvelope|AmbiguousSymbol"):
        decode(plan_for("ls"), data)
