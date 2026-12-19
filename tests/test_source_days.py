"""Caller-supplied synthetic JSON only. No market-data gateway access."""

import json
from decimal import Decimal

import pytest

from ktradelink._source_days import SourceDay, decode_source_days
from ktradelink.models import Candle


def kis():
    return {"rt_cd": "0", "output1": {"stck_shrn_iscd": "005930"}, "output2": [
        dict(stck_bsop_date="20261102", stck_oprc="10", stck_clpr="10.02",
             stck_hgpr="11", stck_lwpr="9", acml_vol="0")
    ]}


def meritz():
    return {"rsp_cd": "0000", "data": [
        dict(date="20261102", oprc=10, hprc=11, lprc=9, stck_clpr=10, acml_vol=0)
    ]}


def toss():
    return {"result": {"candles": [
        dict(timestamp="2026-11-02T00:00:00+09:00", currency="KRW", openPrice="10",
             lowPrice="9", highPrice="11", closePrice="10.123456789123456789", volume="0")
    ]}}


def decode(broker, doc, **changes):
    options = dict(selector="false" if broker == "toss" else "1", http_status=200,
                   venue="BROKER_COMPOSITE" if broker == "toss" else "KRX")
    return decode_source_days(broker, "005930", payload=json.dumps(doc), **(options | changes))


@pytest.mark.parametrize("status", [True, 200.0, 201, 500])
def test_gate_precedes_native(status):
    with pytest.raises(ValueError, match="HTTP"):
        decode("kis", kis(), http_status=status)


@pytest.mark.parametrize("factory,close", [
    (kis, "10.02"), (meritz, "10"), (toss, "10.123456789123456789"),
])
def test_literal_daily_rows_never_become_regular_candles(factory, close):
    pytest.importorskip("_ktradelink_native")
    broker = factory.__name__
    row, = decode(broker, factory())
    assert type(row) is SourceDay and not isinstance(row, Candle)
    assert row.date == "2026-11-02" and row.close == Decimal(close)
    assert row.volume == 0 and row.scope_description
    assert row.selector == ("false" if broker == "toss" else "1")
    for change in ({"venue": "NXT"}, {"selector": "adjusted"}):
        with pytest.raises(ValueError):
            decode(broker, factory(), **change)
    with pytest.raises(ValueError):
        decode(broker, {})


@pytest.mark.parametrize("factory,field,value", [
    (kis, "stck_oprc", "-10"), (kis, "stck_bsop_date", "20260229"), (kis, "acml_vol", 0),
    (meritz, "stck_clpr", 12), (meritz, "acml_vol", "0"), (meritz, "lprc", -10),
    (toss, "currency", "USD"), (toss, "volume", "0.5"), (toss, "openPrice", 10.0),
    (toss, "timestamp", "2026-11-02T00:00:00Z"), (toss, "timestamp", "2026-11-02T09:01:00+09:00"),
])
def test_reject_invalid_or_duplicate_days(factory, field, value):
    pytest.importorskip("_ktradelink_native")
    root = factory()
    rows = root.get("output2") or root.get("data") or root["result"]["candles"]
    rows.append(rows[0])
    with pytest.raises(ValueError):
        decode(factory.__name__, root)
    rows.pop()
    rows[0][field] = value
    with pytest.raises(ValueError):
        decode(factory.__name__, root)


def test_unbound_or_ambiguous_page():
    pytest.importorskip("_ktradelink_native")
    with pytest.raises(ValueError):
        decode("kis", dict(kis(), output1={"stck_shrn_iscd": "000660"}))
    with pytest.raises(ValueError):
        decode("toss", dict(toss(), error=None))
    with pytest.raises(ValueError):
        decode("toss", toss(), venue="KRX")
    with pytest.raises(ValueError):
        decode("meritz", dict(meritz(), rsp_cd="00000"))
    root = meritz()
    root["data"].append(dict(root["data"][0], date="20261030"))
    assert [item.date for item in decode("meritz", root)] == ["2026-10-30", "2026-11-02"]
