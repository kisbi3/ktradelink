"""ADR 0042: ``venue="US"`` finds the exchange. Synthetic values, mocked connections."""

from urllib.parse import parse_qsl, urlsplit

import pytest

import ktradelink as kt
from ktradelink.engine import BrokerEngine
from tests import test_us_equity as kiwoom
from tests.test_kiwoom_bundle import wait_in_big_steps
from tests.test_meritz_reads import answer, replies
from tests.test_meritz_reads import client as meritz_client
from tests.test_us_equity import https as https  # noqa: PLC0414
from tests.test_us_equity_meritz import BAR, DATA, book

BLANK = answer({"iscd": "", "prpr": "0", "crnc_code": ""})


def lookup(*rows):
    return kiwoom.reply({"return_code": 0, "return_msg": "", "list": [
        {"stk_cd": symbol, "stex_tp": code} for symbol, code in rows]}, "usa10098")


def kiwoom_quote(symbol, code):
    return kiwoom.reply({**kiwoom.QUOTE, "stk_cd": symbol, "stex_tp": code}, "usa20100")


def asked(conn):
    parts = urlsplit(conn.request.call_args.args[1])
    query = dict(parse_qsl(parts.query))
    return parts.path.rsplit("/", 1)[1], query["mrkt_cls_code"], query["iscd"]


@pytest.mark.parametrize("code,venue", [("ND", "NASDAQ"), ("NY", "NYSE"), ("NA", "AMEX")])
def test_kiwoom_asks_once_and_remembers(code, venue, https):
    find, first, second = lookup(("SPY", code)), kiwoom_quote("SPY", code), kiwoom_quote("SPY", code)
    https.side_effect = [kiwoom.token(), find, first, second]
    client = kiwoom.client()
    assert [client.fetch_ticker("SPY", venue="US").venue for _ in range(2)] == [venue] * 2
    assert kiwoom.sent(find) == (("POST", "/api/us/stkinfo"), "usa10098", {"stk_cd": "SPY"})
    assert kiwoom.sent(second)[2] == {"stex_tp": code, "stk_cd": "SPY"}


@pytest.mark.parametrize("asked_for,own", [("BRK.B", "BRKb"), ("ALL-B", "ALL_pb"), ("TFIN-", "TFIN_p")])
def test_kiwoom_spells_a_series_its_own_way(asked_for, own, https):
    https.side_effect = [kiwoom.token(), missing := lookup(), found := lookup((own, "NY")),
                         quote := kiwoom_quote(own, "NY")]
    assert kiwoom.client().fetch_ticker(asked_for, venue="US").symbol == asked_for
    assert [kiwoom.sent(c)[2]["stk_cd"] for c in (missing, found, quote)] == [asked_for, own, own]


def test_kiwoom_tries_the_given_spelling_before_its_own(https):
    https.side_effect = [kiwoom.token(), lookup(("BH.A", "NY")), kiwoom_quote("BH.A", "NY"),
                         missing := lookup(), found := lookup(("BRKb", "NY")),
                         quote := kiwoom_quote("BRKb", "NY")]
    client = kiwoom.client()
    assert client.fetch_ticker("BH.A", venue="US").symbol == "BH.A"
    ticker = client.fetch_ticker("BRK.B", venue="US")
    assert (ticker.symbol, ticker.venue) == ("BRK.B", "NYSE")
    assert [kiwoom.sent(c)[2]["stk_cd"] for c in (missing, found, quote)] == ["BRK.B", "BRKb", "BRKb"]


@pytest.mark.parametrize("rows,detail", [
    ([("AMD", "ND")], "stk_cd: SymbolMismatch"), ([("NVDA", "HK")], "stex_tp: UnclearExchange"),
    ([("NVDA", "ND"), ("NVDA", "NY")], "stex_tp: UnclearExchange"), ([("NVDA", "")], "stex_tp: MissingField"),
])
def test_an_unclear_kiwoom_lookup_stops_before_the_quote(rows, detail, https):
    https.side_effect = [kiwoom.token(), lookup(*rows)]
    assert kiwoom.failure(kiwoom.client().fetch_ticker, "NVDA", venue="US").detail == detail


@pytest.mark.parametrize("header,cls,reason", [
    ({"flag": "Y", "key": "A 1"}, kt.IncompleteMarketData, "us_lookup_more_pages_indicated"),
    ({"flag": "N", "key": "A1"}, kt.ResponseSchemaError, "us_lookup_continuation_invalid"),
    ({"flag": "Y"}, kt.ResponseSchemaError, "us_lookup_continuation_invalid"),
])
@pytest.mark.parametrize("rows", [[{"stk_cd": "BRK.B", "stex_tp": "NY"}], []])
def test_an_incomplete_kiwoom_lookup_is_neither_a_match_nor_a_miss(rows, header, cls, reason, https):
    page = kiwoom.reply({"return_code": 0, "return_msg": "", "list": rows}, "usa10098", **header)
    https.side_effect = [kiwoom.token(), page, lookup(("BRK.B", "NY")), kiwoom_quote("BRK.B", "NY")]
    client = kiwoom.client()
    error = kiwoom.failure(client.fetch_ticker, "BRK.B", venue="US")
    assert (type(error), error.reason, https.call_count) == (cls, reason, 2)
    assert client.fetch_ticker("BRK.B", venue="US").venue == "NYSE"  # Nothing was kept.
    assert https.call_count == 4


@pytest.mark.parametrize("symbol,requests", [("ABCDEFGHIJ-B", 1), ("ZZZZQ", 1), ("ZZZ.B", 2), ("ABR-D", 2), ("AAC.UN", 1), ("BRKb", 1)])
def test_an_unlisted_kiwoom_symbol(symbol, requests, https):
    https.side_effect = [kiwoom.token(), *(lookup() for _ in range(requests))]
    error = kiwoom.failure(kiwoom.client().fetch_ticker, symbol, venue="US")
    assert (type(error), error.reason) == (kt.InvalidSymbol, "us_symbol_not_found")


@pytest.mark.parametrize("misses,code,venue", [(0, "OQ", "NASDAQ"), (1, "NY", "NYSE"), (2, "AX", "AMEX")])
def test_meritz_asks_each_exchange_in_turn(misses, code, venue, monkeypatch):
    hit = answer({**DATA, "iscd": "BRK.B"})
    _, connections = replies(monkeypatch, *[BLANK] * misses, hit, answer(book()), hit)
    client = meritz_client()
    result = client.fetch_order_book("BRK.B", venue="US")
    assert (result.symbol, result.venue) == ("BRK.B", venue)
    assert client.fetch_ticker("BRK.B", venue="US").venue == venue
    assert [asked(c) for c in connections] == [
        *(("prices", c, "BRK.B") for c in ("OQ", "NY", "AX")[:misses + 1]),
        ("orderbook", code, "BRK.B"), ("prices", code, "BRK.B")]


@pytest.mark.parametrize("data,reason", [
    ([BLANK] * 3, "us_symbol_not_found"),
    ([answer({**DATA, "iscd": "AMD"})], "quote_rejected_by_decoder"),
    ([answer({**DATA, "iscd": ""})], "quote_rejected_by_decoder"),  # a price without a name
    *(([answer({**DATA, "prpr": bad})], "quote_rejected_by_decoder")  # a name without a usable price
      for bad in ("", "0.0000", "-2", "garbage", None, True)),
    ([answer([])], "quote_rejected_by_decoder"),
    ([{"rsp_cd": "9999", "rsp_msg": "x"}], "quote_status_not_success"),
])
def test_meritz_lookup_problems(data, reason, monkeypatch):
    replies(monkeypatch, *data)
    assert kiwoom.failure(meritz_client().fetch_ticker, "NVDA", venue="US").reason == reason


def test_daily_bars(monkeypatch):
    replies(monkeypatch, answer(DATA), answer([BAR, {**BAR, "date": "20261215"}]))
    assert [bar.venue for bar in kiwoom.daily(meritz_client(), venue="US")] == ["NASDAQ"]


def test_a_class_share_keeps_its_name_in_bars(https):
    https.side_effect = [kiwoom.token(), lookup(), lookup(("BRKb", "NY")),
                         kiwoom.reply(kiwoom.bars("20261222", "20261215"), "usa06012")]
    result = kiwoom.client().fetch_ohlcv("BRK.B", "1d", kiwoom.ms("20261216"), until=kiwoom.ms("20261223"),
                                        venue="US", adjustment="adjusted", session="extended")
    assert [(bar.symbol, bar.venue) for bar in result] == [("BRK.B", "NYSE")]


def test_a_paced_client_waits_inside_one_call_only(monkeypatch, https):
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *args: (args[2], 40))
    now = [10**12]  # A clock that only the client's own waiting moves.
    for module in ("_pacing", "_public_client"):
        monkeypatch.setattr(f"ktradelink.{module}.monotonic_ns", lambda: now[0])
    monkeypatch.setattr("ktradelink._public_client.sleep",
                        lambda seconds: now.__setitem__(0, now[0] + round(seconds * 10**9)))
    https.side_effect = [kiwoom.token(), lookup(("NVDA", "ND")), kiwoom_quote("NVDA", "ND")]
    client = kiwoom.client(rate_limit=True)
    client.fetch_ticker("NVDA", venue="US")
    assert now[0] - 10**12 == 40_000_000
    assert kiwoom.failure(client.fetch_ticker, "NVDA", venue="US").reason == "local_rate_limit"


def test_the_wait_respects_the_deadline(monkeypatch, https):
    wait_in_big_steps(monkeypatch, by_path=False)
    https.side_effect = [kiwoom.token(), lookup(("NVDA", "ND"))]
    error = kiwoom.failure(kiwoom.client(rate_limit=True, deadline_ms=1_900).fetch_ticker, "NVDA", venue="US")
    assert (error.reason, error.delivery) == ("deadline_exceeded", kt.DeliveryState.NOT_SENT)


def test_arguments_are_checked_before_the_lookup(https):
    client = kiwoom.client()
    assert kiwoom.failure(client.fetch_ticker, "005930", venue="US").reason == "invalid_us_symbol"
    assert kiwoom.failure(client.fetch_order_book, "NVDA", venue="US", limit=11).reason == "order_book_limit_out_of_range"
    assert kiwoom.failure(kiwoom.daily, client, venue="US", limit=0).reason == "invalid_daily_interval_or_limit"
    https.assert_not_called()


@pytest.mark.parametrize("broker", ["ls", "toss"])
@pytest.mark.parametrize("symbol", ["BRK.B", "ABR-D", "BRK/B", "BRKb"])
@pytest.mark.parametrize("venue", ["US", "NYSE"])
def test_an_unpublished_spelling_is_never_guessed(broker, symbol, venue, https):
    client = kt.connect(broker, environment="live", credentials=kt.Credentials("k", "s"),
                        allow_network=True, accept_unverified=True)
    error = kiwoom.failure(client.fetch_ticker, symbol, venue=venue)
    assert (type(error), error.reason) == (kt.InvalidSymbol, "us_symbol_spelling_unverified")
    https.assert_not_called()


def test_the_engine_accepts_us(monkeypatch, https):
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *args: (args[2], 0))
    https.side_effect = [kiwoom.token(), lookup(("NVDA", "ND")), kiwoom_quote("NVDA", "ND")]
    with BrokerEngine(environment="paper") as engine:
        engine.add_broker("kiwoom", credentials=kt.Credentials("k", "s"), allow_network=True,
                          accept_unverified=True)
        assert engine.fetch_ticker("kiwoom", "NVDA", venue="US").venue == "NASDAQ"
