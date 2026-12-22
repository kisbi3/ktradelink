"""ADR 0042, Meritz. Synthetic values, every connection is a mock."""

import json
from decimal import Decimal
from urllib.parse import parse_qsl, urlsplit

import pytest

import ktradelink as kt
from ktradelink.models import OrderBookLevel, Ticker
from tests.test_meritz_client import DEVICE
from tests.test_meritz_reads import answer, client, fails, replies
from tests.test_us_equity import daily, ms

DATA = {"iscd": "NVDA", "prpr": "201.4700", "acml_vol": 461734, "prdy_clpr": "202.0400",
        "oprc": "200.5000", "hprc": "203.0000", "lprc": "200.0000", "crnc_code": "USD"}
BAR = {"date": "20261222", "prpr": "201.0000", "oprc": "200.0000", "hprc": "203.0000",
       "lprc": "199.0000", "acml_vol": 5, "dcpn_cnt": 4}


def book(depth=10, **changes):
    data = {"prpr": "1.0000"}
    for rank in range(1, 11):
        used = rank <= depth
        data |= {f"askp{rank}": f"{100 + rank}.5000" if used else "0.0000",
                 f"bidp{rank}": f"{100 - rank}.2500" if used else "0.0000",
                 f"askp_rsqn{rank}": rank if used else 0, f"bidp_rsqn{rank}": 7 if used else 0}
    return data | changes


def request(conn):
    conn.request.assert_called_once()
    (method, target), options = conn.request.call_args.args[:2], conn.request.call_args.kwargs
    parts = urlsplit(target)
    headers = {k.lower(): v for k, v in dict(options["headers"]).items()}
    assert headers["mac_address"] == DEVICE and "user-agent" in headers and not options.get("body")
    return method, parts.path, dict(parse_qsl(parts.query, keep_blank_values=True))


@pytest.mark.parametrize("venue,code", [("NASDAQ", "OQ"), ("NYSE", "NY"), ("AMEX", "AX")])
def test_ticker(venue, code, monkeypatch):
    _, (quote,) = replies(monkeypatch, answer(DATA))
    ticker = client(allow_account=False).fetch_ticker("NVDA", venue=venue)
    assert request(quote) == ("GET", "/market/v1/overseas/prices", {
        "mrkt_div_code": "OV", "mrkt_cls_code": code, "iscd": "NVDA", "dely_rltm_cls_code": "0"})
    assert ticker == Ticker("NVDA", venue, "meritz", Decimal("201.47"), open=Decimal("200.5"),
                            high=Decimal(203), low=Decimal(200), previous_close=Decimal("202.04"),
                            volume=461734)
    assert ticker.currency == "USD"


@pytest.mark.parametrize("data,detail", [
    ({**DATA, "iscd": "AMD"}, "iscd: SymbolMismatch"), ({**DATA, "iscd": ""}, "iscd: MissingField"),
    ({**DATA, "crnc_code": "HKD"}, "crnc_code: UnexpectedCurrency"),
    ({**DATA, "prpr": "0.0000"}, "prpr: ZeroPrice"), ({**DATA, "prpr": None}, "prpr: MissingField"),
    ([], "data: MissingField"), (None, "data: MissingField"),
])
def test_an_unclear_ticker_is_refused(data, detail, monkeypatch):
    replies(monkeypatch, answer(data))
    assert fails(client().fetch_ticker, "NVDA", venue="NASDAQ").detail == detail


@pytest.mark.parametrize("depth,limit,size", [(10, None, 10), (10, 2, 2), (0, None, 0)])
def test_book(depth, limit, size, monkeypatch):
    _, (quote,) = replies(monkeypatch, answer(book(depth)))
    result = client().fetch_order_book("BRKb", venue="NYSE", limit=limit)
    assert request(quote)[1:] == ("/market/v1/overseas/orderbook", {
        "mrkt_div_code": "OV", "mrkt_cls_code": "NY", "iscd": "BRKb", "dely_rltm_cls_code": "0"})
    assert (len(result.asks), len(result.bids)) == (size, size)
    if size:
        assert result.asks[0] == OrderBookLevel(Decimal("101.5"), 1)
        assert result.bids[0] == OrderBookLevel(Decimal("99.25"), 7)


@pytest.mark.parametrize("change", [{"askp3": "0.0000"}, {"bidp2": "99.2500"}, {"askp_rsqn1": None}, {"prpr": "0.0000"}, {"prpr": ""}])
def test_a_broken_book_is_refused(change, monkeypatch):
    replies(monkeypatch, answer(book(**change)))
    assert fails(client().fetch_order_book, "NVDA", venue="NASDAQ").reason == "quote_rejected_by_decoder"


def test_daily(monkeypatch):
    rows = [BAR, {**BAR, "date": "20261221"}, {**BAR, "date": "20261215"}]
    _, (quote,) = replies(monkeypatch, answer(rows, tr_cont="1", tr_cont_key="x  "))
    result = daily(client())
    assert request(quote) == ("GET", "/market/v1/overseas/candles/days", {
        "mrkt_div_code": "OV", "mrkt_cls_code": "OQ", "iscd": "NVDA", "dely_rltm_cls_code": "0",
        "mod_stpr_cls_code": "0", "from": "20261202", "to": "20261222"})
    assert [bar.session_date for bar in result] == ["2026-12-21", "2026-12-22"]
    assert (result[-1].timestamp, result[-1].close, result[-1].volume) == (ms("20261222"), Decimal(201), 5)


@pytest.mark.parametrize("rows,more,reason", [
    ([BAR], "1", "daily_more_pages_indicated"),
    ([], "0", "daily_coverage_unproven"),
    ([{**BAR, "date": "20261223"}], "0", "daily_page_dates_invalid"),
    ([{**BAR, "oprc": "0.0000"}], "0", "quote_rejected_by_decoder"),
    ([BAR, BAR], "0", "quote_rejected_by_decoder"),
])
def test_daily_problems(rows, more, reason, monkeypatch):
    replies(monkeypatch, answer(rows, tr_cont=more))
    assert fails(daily, client()).reason == reason


def test_a_weekend_can_be_empty(monkeypatch):
    replies(monkeypatch, answer([{**BAR, "date": "20261218"}]))
    assert daily(client(), since="20261219", until="20261221") == ()


def test_refusals_and_guards(monkeypatch):
    replies(monkeypatch, {"rsp_cd": "9999", "rsp_msg": "x"})
    error = fails(client().fetch_ticker, "NVDA", venue="NASDAQ")
    assert type(error) is kt.BrokerRejected and json.dumps(error.detail)
    factory, _ = replies(monkeypatch)
    assert type(fails(client().fetch_ticker, "005930", venue="NASDAQ")) is kt.InvalidSymbol
    assert fails(daily, client(), session="regular").reason == "daily_route_not_enabled"
    factory.assert_not_called()
