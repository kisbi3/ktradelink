"""Check the ka11081 binding without substituting the offline ka10081 API."""

from decimal import Decimal

import pytest

from ktradelink._native import decode_kiwoom_regular_daily_candidate as decode
from ktradelink.models import Candle
from ktradelink.models.candle import _session_anchor

PAGE = """{"return_code":0,"stk_cd":"005930","result_list":[{
    "dt":"20261102","open_pric":"10","high_pric":"11","low_pric":"9",
    "cur_prc":"10.0010","trde_qty":"0"
}]}"""


def test_regular_chart_returns_typed_candles():
    bars = decode("005930", "KRX", "adjusted", PAGE)
    assert type(bars) is tuple
    (bar,) = bars
    assert type(bar) is Candle
    assert (bar.broker, bar.venue, bar.symbol) == ("kiwoom", "KRX", "005930")
    assert (bar.timeframe, bar.session, bar.adjustment) == ("1d", "regular", "adjusted")
    assert bar.timestamp == _session_anchor("2026-11-02")
    assert bar.close.as_tuple() == Decimal("10.0010").as_tuple()
    assert bar.volume == 0
    assert bar.complete is bar.source_timestamp is bar.retrieved_at is None
    assert not bar.info


@pytest.mark.parametrize("page", [
    PAGE.replace("005930", "UNKNOWN_SOURCE"),
    PAGE.replace("result_list", "stk_dt_pole_chart_qry"),
    PAGE.replace("20261102", "19700101"),
])
def test_invalid_pages_are_rejected_without_echo(page):
    with pytest.raises(ValueError) as exc:
        decode("005930", "KRX", "adjusted", page)
    assert "UNKNOWN_SOURCE" not in str(exc.value)
