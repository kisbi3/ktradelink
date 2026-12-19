"""Synthetic DB HOGA and Meritz depth. Never issue broker requests."""

import json
from decimal import Decimal

import pytest

import ktradelink as kt
from ktradelink._native import decode_order_book_candidate
from tests.test_public_db_toss import DB_TOKEN, _db_client
from tests.test_public_fetch_ticker import assert_clean, body, connection, serve


def db_book():
    out = {}
    for n in range(1, 6):
        out[f"Askp{n}"] = str(100 + n)
        out[f"Bidp{n}"] = str(100 - n)
        out[f"AskpRsqn{n}"] = str(n)
        out[f"BidpRsqn{n}"] = str(n - 1)
    return {"rsp_cd": "00000", "Out": out}


def test_db_wire_and_depth(monkeypatch):
    pytest.importorskip("_ktradelink_native")
    quote = connection(data=body(db_book()))
    factory = serve(monkeypatch, connection(data=body(DB_TOKEN)), quote, connection(data=body(db_book())))
    c = _db_client()
    with pytest.raises(kt.InvalidParameter):
        c.fetch_order_book("005930", limit=6)
    factory.assert_not_called()
    book = c.fetch_order_book("005930")
    assert (book.venue, book.broker, book.timestamp) == ("KRX", "db", None)
    assert len(book.asks) == len(book.bids) == 5
    assert book.bids[0].quantity == 0
    assert book.asks[0].price == Decimal("101")
    assert quote.request.call_args.args == ("POST", "/api/v1/quote/kr-stock/inquiry/orderbook")
    assert json.loads(quote.request.call_args.kwargs["body"]) == {
        "In": {"InputCondMrktDivCode": "J", "InputIscd1": "005930"}
    }
    headers = quote.request.call_args.kwargs["headers"]
    assert headers["cont_yn"] == "N" and headers["cont_key"] == ""
    assert len(c.fetch_order_book("005930", limit=2).bids) == 2
    assert factory.call_count == 3


@pytest.mark.parametrize("field,value", [
    ("Askp5", "102"), ("Bidp5", "-1"), ("BidpRsqn5", None), ("AskpRsqn5", 1),
])
def test_db_validates_all_five_before_cap(field, value, monkeypatch):
    pytest.importorskip("_ktradelink_native")
    root = db_book()
    root["Out"][field] = value
    serve(monkeypatch, connection(data=body(DB_TOKEN)), connection(data=body(root)))
    with pytest.raises(kt.ResponseSchemaError) as error:
        _db_client().fetch_order_book("005930", limit=1)
    assert_clean(error.value)


def test_meritz_offline_only_first_price_and_mandatory_echo():
    pytest.importorskip("_ktradelink_native")
    data = {"shrn_iscd": "005930", "prpr_hour": "153000"}
    for n in range(1, 11):
        data["askp" + (str(n) if n > 1 else "")] = 100 + n
        data["bidp" + (str(n) if n > 1 else "")] = 100 - n
        data[f"askp_rsqn{n}"] = data[f"bidp_rsqn{n}"] = n

    def decode(status="0000"):
        return decode_order_book_candidate(
            "meritz", "005930", "KRX", json.dumps(dict(data=data, rsp_cd=status)), limit=1
        )

    assert decode().bids[0].price == 99 and decode().timestamp is None
    with pytest.raises(ValueError):
        decode("00000")
    data["shrn_iscd"] = "000660"
    with pytest.raises(ValueError, match="AmbiguousSymbol"):
        decode()
    data["shrn_iscd"] = "005930"
    data["askp10"] = 0
    with pytest.raises(ValueError):
        decode()


def toss_book(stamp="2024-02-29T09:00:00.123+09:00"):
    return {"result": {"timestamp": stamp, "currency": "KRW",
                       "bids": [{"price": "101.20", "volume": "0"},
                                {"price": "100", "volume": "3"}],
                       "asks": [{"price": "99", "volume": "5"}]}}


def test_toss_explicit_composite_preserves_cross_and_update_time(monkeypatch):
    pytest.importorskip("_ktradelink_native")
    from tests.test_public_db_toss import TOSS_TOKEN, _toss_client

    quote = connection(data=body(toss_book()))
    factory = serve(monkeypatch, connection(data=body(TOSS_TOKEN)), quote)
    c = _toss_client()
    with pytest.raises(kt.UnsupportedCapability):
        c.fetch_order_book("0101N0")
    factory.assert_not_called()
    book = c.fetch_order_book("0101N0", venue="BROKER_COMPOSITE")
    assert quote.request.call_args.args == ("GET", "/api/v1/orderbook?symbol=0101N0")
    assert book.timestamp == 1709164800123
    assert book.bids[0].price == Decimal("101.20") > book.asks[0].price
    assert book.bids[0].quantity == 0 and len(book.bids) == 2
    assert book.venue == "BROKER_COMPOSITE" and "KRX + NXT" in book.scope_description


@pytest.mark.parametrize("stamp", [
    "", "2025-02-29T00:00:00Z", "2024-02-29T09:00:00", "1969-12-31T23:59:59Z",
    "2026-01-01T24:00:00Z", "2026-01-01T00:00:00.1234Z", 1, "2024-02-28T09:00:00+08:00",
])
def test_toss_rejects_unsupported_times(stamp):
    pytest.importorskip("_ktradelink_native")
    with pytest.raises(ValueError, match="timestamp"):
        decode_order_book_candidate("toss", "005930", "BROKER_COMPOSITE", json.dumps(toss_book(stamp)))


def test_toss_validates_full_book_and_currency():
    pytest.importorskip("_ktradelink_native")

    def decode(root):
        return decode_order_book_candidate(
            "toss", "005930", "BROKER_COMPOSITE", json.dumps(root), limit=1
        )

    book = decode(toss_book(None))
    assert len(book.bids) == 1 and book.timestamp is None
    for change in ({"currency": "USD"}, {"symbol": "000660"}, {"asks": None},
                   {"bids": [{"price": "1", "volume": "1"}] * 2}):
        invalid = toss_book()
        invalid["result"].update(change)
        with pytest.raises(ValueError):
            decode(invalid)
    with pytest.raises(ValueError):
        decode(dict(toss_book(), error=None))
