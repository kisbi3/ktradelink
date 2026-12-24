"""ADR 0051. Real-time quotes. Synthetic values. The only server is a local one."""

import asyncio
import gc
import json
import shutil
import socket
import ssl
import subprocess
import threading
import time
import types
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

import ktradelink as kt
from ktradelink import _pacing, _stream
from ktradelink._https_transport import HttpsTransport
from ktradelink._stream import QuoteStream, open_link
from ktradelink._stream_wire import CHANNELS, Topic, is_ping, plan_stream, requests, subscriptions
from ktradelink.async_engine import AsyncBrokerEngine
from ktradelink.diagnostics import diagnose, recovery_hint
from ktradelink.models import OrderBookLevel, StreamBook, StreamGap, StreamTrade
from tests import test_us_equity as us
from tests.test_kiwoom_bundle import client as kiwoom_client
from tests.test_meritz_client import credentials as meritz_keys
from tests.test_public_fetch_ticker import QUOTE_BODIES
from tests.test_us_equity import https as https  # noqa: PLC0414

TOKEN = "synthetic-stream-token"
BOTH = ("trades", "order_book")
KRX = (("005930", "005930", "KRX"),)
US = (("BRK.B", "BRKb", "NYSE"),)
OK = {"LOGIN": {"trnm": "LOGIN", "return_code": 0, "return_msg": "", "sor_yn": "Y"},
      "REG": {"trnm": "REG", "return_code": 0, "return_msg": ""}}
K_TRADE = {"20": "172024", "10": "-181300", "15": "-3", "13": "15580951", "9081": "KRX", "290": "2"}
K_US_TRADE = {"20": "032000", "51020": "032000", "22": "20261223", "10": "+135.0700", "15": "+25", "13": "331"}


def k_book(us=False):
    row = {"21": "172024"}
    for rank in range(10):
        row |= {str(41 + rank): f"+{101 + rank}", str(51 + rank): f"-{100 - rank}",
                str(61 + rank): str(rank + 1), str(71 + rank): str(rank + 2)}
    return row


def real(kind, values, item="005930", **more):
    return {"trnm": "REAL", "data": [{"type": kind, "name": "x", "item": item, "values": values, **more}]}


def m_answer(kind, code="00000"):
    return {"header": {"tr_type": "1", "tr_cd": kind, "rsp_cd": code, "rsp_msg": "x"}, "body": {}}


M_TRADE = {"shrn_iscd": "005930", "bsop_hour": "172300", "prpr": "181100", "cntg_vol": "10", "acml_vol": "99",
           "cntg_cls_code": "1", "hour_cls_code": "0", "askp1": "0", "bidp1": "0"}
M_US = {"iscd": "NY@BRK.B", "dely_yn": "0", "acpl_date": "20261223", "acpl_hour": "032315",
        "korea_date": "20261223", "korea_hour": "172315"}
M_US_TRADE = {**M_US, "prpr": "135.2000", "cnqn": "75", "acml_vol": "1652980"}


def m_book(us=False):
    sizes = ("shnu_aspr_rsqn", "seln_aspr_rsqn") if us else ("bidp_rsqn", "askp_rsqn")
    row = dict(M_US) if us else {"shrn_iscd": "005930", "bsop_hour": "172303", "hour_cls_code": "0"}
    for rank in range(1, 11):
        row |= {f"bidp{rank}": str(101 - rank), f"askp{rank}": str(100 + rank),
                f"{sizes[0]}{rank}": str(rank + 1), f"{sizes[1]}{rank}": str(rank)}
    return row


def m_data(kind, body, key="005930"):
    return {"header": {"tr_cd": kind, "tr_key": key}, "body": body}


class Server:
    """Scripted connections in place of ``open_link``. Each script is a list of messages.

    ``("close", code)`` ends the connection.
    """

    def __init__(self, monkeypatch, *scripts, answer=True):
        self.scripts, self.links, self.answer = list(scripts), [], answer
        monkeypatch.setattr(_stream, "BACKOFF_S", (0.0, 0.0, 0.0))
        monkeypatch.setattr(_stream, "open_link", self.connect)

    async def connect(self, host, port, path):
        if not self.scripts:
            raise kt.TransportError("stream_connect_failed", stage="stream")
        script = self.scripts.pop(0)
        if isinstance(script, Exception):
            raise script
        link = FakeLink((host, port, path), script, self.answer)
        self.links.append(link)
        return link


class FakeLink:
    def __init__(self, address, script, answer):
        self.address, self.script, self.answer = address, list(script), answer
        self.sent, self.pending, self.closed = [], [], threading.Event()

    async def send(self, text):
        self.sent.append(text)
        root = json.loads(text) if text[0] == "{" else {}
        if not self.answer or is_ping(root) or not root:
            return
        self.pending.append(OK[root["trnm"]] if "trnm" in root else m_answer(root["body"]["tr_cd"]))

    async def receive(self):
        while not self.pending and not self.script:
            if self.closed.is_set():
                raise _stream._Lost(None)
            await asyncio.sleep(0.002)
        step = (self.pending or self.script).pop(0)
        if type(step) is tuple:
            raise _stream._Lost(step[1])
        return step if type(step) is str else json.dumps(step)

    async def close(self):
        self.closed.set()


def stream(broker="kiwoom", listings=KRX, channels=BOTH, *, buffer=100, token=lambda: TOKEN, environment=None):
    plan = plan_stream(broker, environment or ("paper" if broker == "kiwoom" else "live"), listings, channels)
    return QuoteStream(plan, token, buffer=buffer, on_end=lambda _: None)._start()


def fails(call, *args, **kwargs):
    with pytest.raises(kt.KTradeLinkError) as caught:
        call(*args, **kwargs)
    assert TOKEN not in str(caught.value) and caught.value.__cause__ is None
    assert diagnose(caught.value).code == caught.value.reason
    return caught.value


def ms(*parts):
    return int(datetime(*parts, tzinfo=UTC).timestamp()) * 1000


def connect_once(port, path):
    asyncio.run(open_link("localhost", port, path))


# --- requests, as published


def test_kiwoom_signs_in_and_registers_as_in_its_examples():
    plan = plan_stream("kiwoom", "paper", (*KRX, ("000660", "000660", "KRX")), BOTH)
    assert (plan.host, plan.port, plan.path) == ("mockapi.kiwoom.com", 10000, "/api/dostk/websocket")
    assert requests(plan, TOKEN) == [
        ("LOGIN", None, {"trnm": "LOGIN", "token": TOKEN}),
        ("REG", None, {"trnm": "REG", "grp_no": "1", "refresh": "1",
                 "data": [{"item": ["005930", "000660"], "type": ["0B", "0D"]}]})]
    plan = plan_stream("kiwoom", "live", US, BOTH)
    assert (plan.host, plan.path) == ("api.kiwoom.com", "/api/us/websocket")
    assert requests(plan, TOKEN)[1][2]["data"] == [
        {"item": [{"jmcode": "BRKb", "stex_tp": "NY"}], "type": ["FE", "FT"]}]


def test_meritz_registers_one_feed_at_a_time():
    plan = plan_stream("meritz", "live", US, BOTH)
    assert (plan.host, plan.port, plan.path) == ("openapi.imeritz.com", 29443, "/websocket")
    kinds = ["ohhts_exst_cntd", "ohhts_exst_cntg", "ohhts_exst_cnta", "ohhts_exst_aspr"]
    assert requests(plan, TOKEN) == [
        (kind, "NY@BRKb", {"header": {"token": f"Bearer {TOKEN}", "tr_type": "1"},
                "body": {"tr_cd": kind, "tr_key": "NY@BRKb"}}) for kind in kinds]
    assert [name for name, _, _ in requests(plan_stream("meritz", "live", KRX, BOTH), TOKEN)] == [
        "ohhts_stck_cntg", "ohhts_stck_aspr"]
    assert [subscriptions("meritz", venue, BOTH) for venue in ("KRX", "US", "NYSE")] == [2, 4, 4]


def test_meritz_waits_for_each_answer_before_the_next_request(monkeypatch):
    server = Server(monkeypatch, [m_answer("ohhts_stck_cntg"), m_data("ohhts_stck_cntg", M_TRADE)], answer=False)
    monkeypatch.setattr(_stream, "ANSWER_S", 0.05)
    error = fails(stream, "meritz")
    assert (type(error), error.reason) == (kt.TransportError, "stream_answer_timeout")
    (link,) = server.links
    assert [json.loads(text)["body"]["tr_cd"] for text in link.sent] == ["ohhts_stck_cntg", "ohhts_stck_aspr"]
    assert link.closed.is_set()


# --- events


def test_kiwoom_trades_and_books(monkeypatch):
    Server(monkeypatch, [real("0B", K_TRADE), real("0D", k_book()), real("0B", {**K_TRADE, "15": "+7"})])
    with stream() as events:
        trade, book, bought = (events.read(2) for _ in range(3))
        assert events.last_received_at == bought.received_at and events.ignored == 0
    assert trade == StreamTrade("005930", "KRX", "kiwoom", Decimal(181300), 3, 15580951, "sell", None,
                                "17:20:24", None, trade.received_at, executed_on="KRX")
    assert (bought.side, bought.volume, bought.currency) == ("buy", 7, "KRW")
    assert type(book) is StreamBook and (book.time, book.timestamp) == ("17:20:24", None)
    assert len(book.bids) == len(book.asks) == 10
    assert book.bids[0] == OrderBookLevel(Decimal(100), 2) and book.asks[0] == OrderBookLevel(Decimal(101), 1)


def test_kiwoom_us_trade_keeps_the_callers_symbol_and_claims_no_side(monkeypatch):
    Server(monkeypatch, [real("FE", K_US_TRADE, "BRKb", stexTp="NY"), real("FT", k_book(), "BRKb", stexTp="NY")])
    with stream(listings=US) as events:
        trade, book = events.read(2), events.read(2)
    assert trade == StreamTrade("BRK.B", "NYSE", "kiwoom", Decimal("135.0700"), 25, 331, None, "+", "03:20:00",
                                ms(2026, 12, 23, 8, 20), trade.received_at)
    assert (book.symbol, book.timestamp, trade.currency, book.currency) == ("BRK.B", None, "USD", "USD")


def test_meritz_trades_and_books(monkeypatch):
    Server(monkeypatch, [m_data("ohhts_stck_cntg", M_TRADE), m_data("ohhts_stck_aspr", m_book())])
    with stream("meritz") as events:
        trade, book = events.read(2), events.read(2)
    # The side is the observed one, not the documented one (ADR 0055).
    assert trade == StreamTrade("005930", "KRX", "meritz", Decimal(181100), 10, 99, "sell", "1", "17:23:00", None,
                                trade.received_at, executed_on="KRX")
    assert book.bids[0] == OrderBookLevel(Decimal(100), 2) and book.asks[0] == OrderBookLevel(Decimal(101), 1)


def test_meritz_us_events_have_a_date(monkeypatch):
    listing = (("BRK.B", "BRK.B", "NYSE"),)
    Server(monkeypatch, [m_data("ohhts_exst_cntd", M_US_TRADE, "NY@BRK.B"),
                         m_data("ohhts_exst_aspr", {**m_book(True), "dely_yn": "1"}, "NY@BRK.B")])
    with stream("meritz", listing) as events:
        trade, book = events.read(2), events.read(2)
    assert trade == StreamTrade("BRK.B", "NYSE", "meritz", Decimal("135.2000"), 75, 1652980, None, None, "03:23:15",
                                ms(2026, 12, 23, 8, 23, 15), trade.received_at, False)
    assert (book.timestamp, book.delayed, book.bids[0].quantity) == (trade.timestamp, True, 2)


@pytest.mark.parametrize("day,clock,korea_day,korea,ok", [
    ("20260708", "235959", "20260709", "125959", True), ("20261223", "000000", "20261223", "140000", True),
    ("20261101", "013000", "20261101", "143000", True), ("20261101", "013000", "20261101", "153000", True),
    ("20260308", "023000", "20260308", "163000", False), ("20261223", "032315", "20261223", "162315", False),
    ("20261222", "032315", "20261223", "172315", False), ("20261223", "032315", "20261223", "172316", False),
    ("2026122", "032315", "20261223", "172315", False), ("20261223", "032315", "20261323", "172315", False)])
def test_both_meritz_clocks_must_name_one_instant(day, clock, korea_day, korea, ok, monkeypatch):
    row = {**M_US_TRADE, "acpl_date": day, "acpl_hour": clock, "korea_date": korea_day, "korea_hour": korea}
    Server(monkeypatch, [m_data("ohhts_exst_cntg", row, "NY@BRK.B")])
    with stream("meritz", (("BRK.B", "BRK.B", "NYSE"),), ("trades",)) as events:
        if ok:
            hour = int(korea[:2]) - 9
            expected = ms(int(korea_day[:4]), int(korea_day[4:6]), int(korea_day[6:]), hour, int(korea[2:4]),
                          int(korea[4:]))
            assert events.read(2).timestamp == expected
        else:
            assert fails(events.read, 2).reason == "stream_message_invalid"


def test_expected_prices_and_unknown_messages_are_counted_and_not_shown(monkeypatch):
    Server(monkeypatch, [*(m_data("ohhts_stck_cntg", {**M_TRADE, "hour_cls_code": code}) for code in "BCAD"),
                         m_data("ohhts_stck_cntg", M_TRADE)])
    with stream("meritz") as events:
        assert events.read(2).time == "17:23:00" and events.ignored == 4
    Server(monkeypatch, [{"trnm": "SYSTEM", "code": "x"}, real("0s", {"215": "3"}, ""), real("0B", K_TRADE)])
    with stream() as events:
        assert events.read(2).volume == 3 and events.ignored == 2


def test_kiwoom_writes_a_blank_where_a_sign_would_be(monkeypatch):
    Server(monkeypatch, [real("0B", {**K_TRADE, "10": " 181300"}), real("0D", {**k_book(), "41": " 101", "60": " 91"}),
                         real("0D", {**k_book(), "50": " 0", "70": "0"})])
    with stream() as events:
        assert events.read(2).price == Decimal(181300)
        book, short = events.read(2), events.read(2)
    assert (book.asks[0].price, book.bids[9].price) == (Decimal(101), Decimal(91)) and len(short.asks) == 9


@pytest.mark.parametrize("price", ["  181300", " +181300", "181300 ", "+ 181300", "\t181300", " ", "--181300", " 1 8"])
def test_no_other_blank_is_accepted(price, monkeypatch):
    Server(monkeypatch, [real("0B", {**K_TRADE, "10": price})])
    with stream() as events:
        assert fails(events.read, 2).detail == "10: InvalidNumber"
    Server(monkeypatch, [real("0D", {**k_book(), "41": price})])
    with stream() as events:
        assert fails(events.read, 2).reason == "stream_message_invalid"


def test_empty_ranks_at_the_end_are_left_out(monkeypatch):
    row = k_book()
    for rank in range(3, 10):
        row |= {str(41 + rank): "0", str(61 + rank): "0", str(51 + rank): "", str(71 + rank): ""}
    Server(monkeypatch, [real("0D", row)])
    with stream() as events:
        book = events.read(2)
    assert (len(book.asks), len(book.bids)) == (3, 3)


BAD = {
    "kiwoom": [
        ("not json", "root: InvalidEnvelope"), ("[]", "root: InvalidEnvelope"),
        ('{"trnm":"REAL","trnm":"REAL"}', "root: InvalidEnvelope"),
        ({"trnm": "REAL", "data": {}}, "data: InvalidEnvelope"),
        (real("0B", []), "values: InvalidEnvelope"), (real("0B", K_TRADE, "000660"), "topic: NotSubscribed"),
        (real("0B", {**K_TRADE, "10": ""}), "10: MissingField"), (real("0B", {**K_TRADE, "10": "0"}), "10: ZeroPrice"),
        (real("0B", {**K_TRADE, "15": ""}), "15: MissingField"), (real("0B", {**K_TRADE, "15": "1.5"}), "15: InvalidNumber"),
        (real("0B", {**K_TRADE, "20": "250000"}), "20: InvalidTimestamp"),
        (real("0B", {**K_TRADE, "9081": "NXT"}), "9081: VenueMismatch"),
        (real("0D", {**k_book(), "42": "0", "62": "0"}), "43: IncompleteLevel"),
        (real("0D", {**k_book(), "61": "-1"}), "41: IncompleteLevel"),
    ],
    "meritz": [
        ({"body": {}}, "header: InvalidEnvelope"), (m_data("ohhts_stck_cntg", M_TRADE, "000660"), "topic: NotSubscribed"),
        (m_data("ohhts_nxt_cntg", M_TRADE), "topic: NotSubscribed"),
        (m_data("ohhts_stck_cntg", {**M_TRADE, "shrn_iscd": "000660"}), "shrn_iscd: UnexpectedSymbol"),
        (m_data("ohhts_stck_cntg", {**M_TRADE, "prpr": "0"}), "prpr: ZeroPrice"),
        (m_data("ohhts_stck_cntg", {**M_TRADE, "prpr": "-5"}), "prpr: NegativePrice"),
        (m_data("ohhts_stck_cntg", {**M_TRADE, "cntg_vol": "-5"}), "cntg_vol: NegativeVolume"),
        (m_data("ohhts_stck_cntg", {**M_TRADE, "cntg_vol": ""}), "cntg_vol: MissingField"),
        (m_data("ohhts_stck_aspr", {**m_book(), "askp2": "0", "askp_rsqn2": "0"}), "askp3: IncompleteLevel"),
    ],
}


@pytest.mark.parametrize("broker,message,detail", [(b, *case) for b, cases in BAD.items() for case in cases])
def test_an_unreadable_message_ends_the_stream_visibly(broker, message, detail, monkeypatch):
    good = real("0B", K_TRADE) if broker == "kiwoom" else m_data("ohhts_stck_cntg", M_TRADE)
    server = Server(monkeypatch, [good, message, good])
    with stream(broker) as events:
        assert type(events.read(2)) is StreamTrade
        for _ in range(2):  # The error stays.
            error = fails(events.read, 2)
            assert (type(error), error.reason, error.stage, error.detail) == (
                kt.ResponseSchemaError, "stream_message_invalid", "stream", detail)
        with pytest.raises(kt.ResponseSchemaError):
            next(events)
        assert events.closed
    assert len(server.links) == 1


@pytest.mark.parametrize("code,cls,reason", [
    ("WSC00106", kt.BrokerRejected, "stream_refused_by_broker"), ("WSC00110", kt.RateLimitExceeded, "stream_session_limit")])
@pytest.mark.parametrize("message", [
    {}, {"trnm": "PING"}, {"trnm": "PING", "rsp_cd": "00000"}, m_data("ohhts_stck_cntg", M_TRADE),
    {**m_answer("ohhts_stck_cntg"), "header": None}])
@pytest.mark.parametrize("place", [None, "header", "body"])
def test_a_failure_code_of_meritz_ends_an_open_stream_without_its_data(place, message, code, cls, reason, monkeypatch):
    good = m_data("ohhts_stck_cntg", M_TRADE)
    server = Server(monkeypatch, [good, coded(message, place, code), good])
    with stream("meritz") as events:
        assert type(events.read(2)) is StreamTrade
        error = fails(events.read, 2)
        assert (type(error), error.reason, error.detail) == (cls, reason, f"rsp_cd: {code}")
    assert len(server.links) == 1 and not any("PING" in text for text in server.links[0].sent)


def coded(message, place, code):
    if place is None:
        return {**message, "rsp_cd": code}
    return {**message, place: {**(message.get(place) or {}), "rsp_cd": code}}


@pytest.mark.parametrize("code,cls,reason", [
    ("WSC00106", kt.BrokerRejected, "stream_refused_by_broker"), ("WSC00110", kt.RateLimitExceeded, "stream_session_limit")])
@pytest.mark.parametrize("message", [{"trnm": "PING"}, {"trnm": "PING", "rsp_cd": "00000"}])
@pytest.mark.parametrize("place", [None, "header", "body"])
@pytest.mark.parametrize("again", [False, True])
def test_a_refusal_that_calls_itself_a_ping_opens_nothing(again, place, message, code, cls, reason, monkeypatch):
    """Before the first confirmation, and before the one after a lost connection."""
    good = [m_answer("ohhts_stck_cntg"), m_data("ohhts_stck_cntg", M_TRADE)]
    refused = [coded(message, place, code), *good]
    if again:
        server = Server(monkeypatch, [*good, ("close", 1006)], refused, good, answer=False)
        with stream("meritz", channels=("trades",)) as events:
            assert [type(events.read(2)) for _ in range(2)] == [StreamTrade, StreamGap]
            error = fails(events.read, 2)
    else:
        server = Server(monkeypatch, refused, good, answer=False)
        error = fails(stream, "meritz", channels=("trades",))
    assert (type(error), error.reason, error.detail) == (cls, reason, f"rsp_cd: {code}")
    assert len(server.links) == 1 + again and not any("PING" in text for link in server.links for text in link.sent)


def test_a_book_out_of_order_is_refused(monkeypatch):
    Server(monkeypatch, [real("0D", {**k_book(), "42": "+101"})])
    with stream() as events:
        assert fails(events.read, 2).reason == "stream_message_invalid"


@pytest.mark.parametrize("broker,message,detail", [
    ("kiwoom", real("0D", {"21": "172024"}), "51: MissingField"),
    ("kiwoom", real("0D", {k: v for k, v in k_book().items() if k != "70"}), "70: MissingField"),
    ("kiwoom", real("0D", {**k_book(), "50": None}), "50: MissingField"),
    ("kiwoom", real("0D", {**k_book(), "50": "0e7", "70": "0"}), "50: InvalidNumber"),
    ("kiwoom", real("0B", {**K_TRADE, "13": "-1"}), "13: NegativeVolume"),
    ("meritz", m_data("ohhts_stck_aspr", {"shrn_iscd": "005930", "bsop_hour": "172303"}), "bidp1: MissingField"),
    ("meritz", m_data("ohhts_stck_aspr", {**m_book(), "askp10": "0e7", "askp_rsqn10": "0"}), "askp10: InvalidNumber"),
    ("meritz", m_data("ohhts_stck_cntg", {**M_TRADE, "acml_vol": "-1"}), "acml_vol: NegativeVolume")])
def test_missing_or_impossible_values_are_not_an_empty_book(broker, message, detail, monkeypatch):
    Server(monkeypatch, [message])
    with stream(broker) as events:
        assert fails(events.read, 2).detail == detail


@pytest.mark.parametrize("volume,sign", [("+25", "+"), ("-25", "-"), ("25", None)])
def test_the_unexplained_sign_of_a_us_volume_is_passed_on(volume, sign, monkeypatch):
    Server(monkeypatch, [real("FE", {**K_US_TRADE, "15": volume}, "BRKb", stexTp="NY")])
    with stream(listings=US) as events:
        trade = events.read(2)
    assert (trade.volume, trade.side, trade.side_code) == (25, None, sign)


# --- pings


@pytest.mark.parametrize("ping", ["PING", '{"trnm":"PING"}', '{"trnm": "PING", "x": "1"}'])
def test_a_ping_is_returned_unchanged_even_when_nobody_reads(ping, monkeypatch):
    server = Server(monkeypatch, [ping, ping])
    with stream() as events:
        deadline = time.monotonic() + 5
        while server.links[0].sent.count(ping) < 2 and time.monotonic() < deadline:
            time.sleep(0.005)
        assert server.links[0].sent.count(ping) == 2
        assert events.read(0) is None and events.last_received_at is None


# --- refusals


@pytest.mark.parametrize("broker,script,cls,reason,detail", [
    ("kiwoom", [{"trnm": "LOGIN", "return_code": 8005, "return_msg": f"x {TOKEN} [8005:x]"}],
     kt.AuthenticationError, "stream_sign_in_refused", "return_code: 8005 [8005]"),
    ("kiwoom", [("close", 1008)], kt.BrokerRejected, "stream_refused_by_broker", "close_code: 1008"),
    ("kiwoom", [OK["LOGIN"], {"trnm": "REG", "return_code": 1, "return_msg": TOKEN}],
     kt.BrokerRejected, "stream_refused_by_broker", "return_code: 1"),
    ("kiwoom", [OK["REG"]], kt.ResponseSchemaError, "stream_answer_unexpected", None),
    ("kiwoom", [("close", 1000)], kt.BrokerUnavailable, "stream_closed_by_broker", None),
    ("meritz", [("close", 1006)], kt.TransportError, "stream_connection_lost", None),
    ("meritz", [m_answer("ohhts_stck_cntg", "WSC00110")], kt.RateLimitExceeded, "stream_session_limit",
     "rsp_cd: WSC00110"),
    ("meritz", [m_answer("ohhts_stck_cntg", "EGW00202")], kt.BrokerRejected, "stream_refused_by_broker",
     "rsp_cd: EGW00202"),
    ("meritz", [m_answer("ohhts_stck_cntg", TOKEN)], kt.BrokerRejected, "stream_refused_by_broker", None),
    # The shape of a real refusal: no header at all. Published examples allow null, too.
    ("meritz", [{"rsp_cd": "WSC00106", "rsp_msg": "x"}], kt.BrokerRejected, "stream_refused_by_broker", "rsp_cd: WSC00106"),
    ("meritz", [{"header": None, "body": None, "rsp_cd": "WSC00110", "rsp_msg": TOKEN}],
     kt.RateLimitExceeded, "stream_session_limit", "rsp_cd: WSC00110"),
    ("meritz", [{"rsp_cd": TOKEN}], kt.BrokerRejected, "stream_refused_by_broker", None),
    ("meritz", [{"rsp_cd": None}], kt.BrokerRejected, "stream_refused_by_broker", None),
    ("meritz", [{"rsp_cd": "00000", "rsp_msg": "x"}], kt.ResponseSchemaError, "stream_answer_unexpected", None),
    ("meritz", [{"header": [], "rsp_cd": "WSC00106"}], kt.BrokerRejected, "stream_refused_by_broker", "rsp_cd: WSC00106"),
    ("meritz", [{"header": [], "rsp_cd": "00000"}], kt.ResponseSchemaError, "stream_message_invalid", "header: InvalidEnvelope"),
    # Next to a header that confirms, and in a message that calls itself a ping.
    ("meritz", [{**m_answer("ohhts_stck_cntg"), "rsp_cd": "WSC00106"}], kt.BrokerRejected, "stream_refused_by_broker",
     "rsp_cd: WSC00106"),
    ("meritz", [{**m_answer("ohhts_stck_cntg"), "rsp_cd": "WSC00110"}], kt.RateLimitExceeded, "stream_session_limit",
     "rsp_cd: WSC00110"),
    ("meritz", [{**m_answer("ohhts_stck_cntg"), "body": {"rsp_cd": "WSC00106"}}], kt.BrokerRejected, "stream_refused_by_broker",
     "rsp_cd: WSC00106"),
    ("meritz", [{"trnm": "PING", "rsp_cd": "WSC00110"}], kt.RateLimitExceeded, "stream_session_limit", "rsp_cd: WSC00110"),
    ("kiwoom", [{"trnm": "PING", "return_code": 1}], kt.BrokerRejected, "stream_refused_by_broker", "return_code: 1"),
    ("meritz", [m_answer("ohhts_stck_aspr")], kt.ResponseSchemaError, "stream_answer_unexpected", None),
])
def test_a_refusal_is_raised_when_the_stream_is_opened(broker, script, cls, reason, detail, monkeypatch):
    server = Server(monkeypatch, script, answer=False)
    error = fails(stream, broker)
    assert (type(error), error.reason, error.detail, error.stage) == (cls, reason, detail, "stream")
    assert len(server.links) == 1 and server.links[0].closed.is_set()


# --- gaps


@pytest.mark.parametrize("code", [None, 1001, 1006, 1011])
def test_a_lost_connection_shows_as_a_gap_and_is_made_again(code, monkeypatch):
    server = Server(monkeypatch, [real("0B", K_TRADE), ("close", code)],
                    kt.TransportError("stream_connect_failed", stage="stream"),
                    [real("0B", {**K_TRADE, "15": "+9"})])
    with stream() as events:
        first, gap, second = (events.read(2) for _ in range(3))
    assert (first.volume, gap, second.volume) == (3, StreamGap("connection_lost"), 9)
    assert [link.sent for link in server.links] == [server.links[0].sent] * 2  # Only the same requests.


def m_trade(volume):
    return m_data("ohhts_stck_cntg", {**M_TRADE, "cntg_vol": str(volume)})


@pytest.mark.parametrize("buffer", [100, 2, 1])
@pytest.mark.parametrize("ending", [[("close", 1006)], []])
def test_quotes_of_a_failed_attempt_are_followed_by_a_gap(ending, buffer, monkeypatch):
    acks = [m_answer("ohhts_stck_cntg"), m_answer("ohhts_stck_aspr")]
    server = Server(monkeypatch, [*acks, m_trade(1), ("close", 1006)], [acks[0], m_trade(2), *ending],
                    [*acks, m_trade(3)], answer=False)
    monkeypatch.setattr(_stream, "ANSWER_S", 0.1)
    with stream("meritz", buffer=buffer) as events:
        if buffer < 100:  # Read nothing until all of it has arrived.
            deadline = time.monotonic() + 5
            while not (len(server.links) == 3 and events._shown == 3) and time.monotonic() < deadline:
                time.sleep(0.005)
        seen, volume = [], 0
        while volume != 3:
            event = events.read(2)
            volume = getattr(event, "volume", 0)
            seen.append(volume or event)
    gap = StreamGap("connection_lost")
    assert seen == {100: [1, gap, 2, gap, 3], 2: [StreamGap("connection_lost", 2), gap, 3],
                    1: [StreamGap("connection_lost", 2), 3]}[buffer]


@pytest.mark.parametrize("code", [1002, 1003, 1007, 1008, 1009, 1010, 3000, 4001])
@pytest.mark.parametrize("while_opening", [False, True])
def test_a_refusing_close_code_is_final(code, while_opening, monkeypatch):
    first = [OK["LOGIN"], OK["REG"], ("close", 1006 if while_opening else code)]
    server = Server(monkeypatch, first, [("close", code)], [], answer=False)
    with stream() as events:
        if while_opening:
            assert events.read(2) == StreamGap("connection_lost")
        error = fails(events.read, 2)
    assert (type(error), error.reason, error.detail) == (
        kt.BrokerRejected, "stream_refused_by_broker", f"close_code: {code}")
    assert len(server.links) == 1 + while_opening


def test_a_wrong_certificate_is_final_when_reconnecting(monkeypatch):
    server = Server(monkeypatch, [("close", 1006)], kt.TransportError("tls_handshake_failed", stage="stream"), [])
    with stream() as events:
        assert events.read(2) == StreamGap("connection_lost")
        assert fails(events.read, 2).reason == "tls_handshake_failed"
    assert len(server.links) == 1 and len(server.scripts) == 1


@pytest.mark.parametrize("change", [{"tr_type": "2"}, {"tr_key": "000660"}, {"tr_type": None}, {"tr_type": 1}])
@pytest.mark.parametrize("reconnect", [False, True])
def test_an_answer_about_something_else_is_no_subscription(change, reconnect, monkeypatch):
    wrong = m_answer("ohhts_stck_cntg")
    wrong["header"] |= change
    good = [m_answer("ohhts_stck_cntg"), ("close", 1006)]
    Server(monkeypatch, *([good] if reconnect else []), [wrong], [], answer=False)
    if reconnect:
        with stream("meritz", channels=("trades",)) as events:
            assert events.read(2) == StreamGap("connection_lost")
            assert fails(events.read, 2).reason == "stream_answer_unexpected"
    else:
        assert fails(stream, "meritz", channels=("trades",)).reason == "stream_answer_unexpected"


def test_a_registration_answer_must_name_its_action(monkeypatch):
    answer = m_answer("ohhts_stck_cntg")
    del answer["header"]["tr_type"]
    Server(monkeypatch, [answer], [], answer=False)
    assert fails(stream, "meritz", channels=("trades",)).reason == "stream_answer_unexpected"


KEYED = m_answer("ohhts_stck_cntg")
KEYED["header"]["tr_key"] = "000660"


@pytest.mark.parametrize("broker,message,reason,detail", [
    ("meritz", m_answer("ohhts_stck_cntg"), "stream_answer_unexpected", None),
    ("meritz", KEYED, "stream_answer_unexpected", None),
    ("kiwoom", {"trnm": "REMOVE", "return_code": 0, "return_msg": ""}, "stream_answer_unexpected", None),
    ("kiwoom", OK["REG"], "stream_answer_unexpected", None),
    ("kiwoom", {"trnm": "REMOVE"}, "stream_message_invalid", "return_code: MissingField"),
    ("kiwoom", {**real("0B", K_TRADE), "return_code": 1}, "stream_refused_by_broker", "return_code: 1")])
def test_an_answer_that_nothing_asked_for_ends_the_stream(broker, message, reason, detail, monkeypatch):
    trade = real("0B", K_TRADE) if broker == "kiwoom" else m_data("ohhts_stck_cntg", M_TRADE)
    server = Server(monkeypatch, [message, trade], [])
    with stream(broker) as events:
        error = fails(events.read, 2)
    assert (error.reason, error.detail) == (reason, detail) and len(server.links) == 1


@pytest.mark.parametrize("answer", ["LOGIN", "REG"])
def test_a_kiwoom_answer_without_its_code_is_final(answer, monkeypatch):
    good = [OK["LOGIN"], OK["REG"], ("close", 1006)]
    bad = [OK["LOGIN"]] * (answer == "REG") + [{"trnm": answer}]
    server = Server(monkeypatch, good, bad, [], answer=False)
    with stream() as events:
        assert events.read(2) == StreamGap("connection_lost")
        assert fails(events.read, 2).detail == "return_code: MissingField"
    assert len(server.links) == 2


def test_quotes_with_a_good_code_are_shown(monkeypatch):
    Server(monkeypatch, [{**real("0B", K_TRADE), "return_code": 0}])
    with stream() as events:
        assert events.read(2).volume == 3


@pytest.mark.parametrize("code,shown,side", [
    ("1", "1", "sell"), ("2", "2", "buy"),  # As observed, the opposite of the specification (ADR 0055).
    ("7", "7", None), ("", None, None), (TOKEN, "error", None), ("12", "error", None)])
def test_a_meritz_side_is_the_observed_one_and_only_one_character_of_the_code_is_passed_on(code, shown, side, monkeypatch):
    Server(monkeypatch, [m_data("ohhts_stck_cntg", {**M_TRADE, "cntg_cls_code": code})])
    with stream("meritz") as events:
        if shown != "error":
            trade = events.read(2)
            assert (trade.side, trade.side_code) == (side, shown)
            return
        error = fails(events.read, 2)
    assert error.detail == "cntg_cls_code: InvalidValue" and TOKEN not in repr(error)


def test_no_quote_is_shown_before_the_sign_in(monkeypatch):
    good = [OK["LOGIN"], OK["REG"], ("close", 1011)]
    server = Server(monkeypatch, good, [real("0B", K_TRADE), OK["LOGIN"]], [], answer=False)
    with stream() as events:
        assert events.read(2) == StreamGap("connection_lost")
        error = fails(events.read, 2)
    assert (error.reason, error.detail) == ("stream_message_invalid", "topic: NotSubscribed")
    assert len(server.links) == 2 and len(server.links[1].sent) == 1


def test_no_quote_is_shown_before_its_share_was_requested(monkeypatch):
    two = (("005930", "005930", "KRX"), ("000660", "000660", "KRX"))
    ack = m_answer("ohhts_stck_cntg")
    early = m_data("ohhts_stck_cntg", {**M_TRADE, "shrn_iscd": "000660"}, "000660")
    server = Server(monkeypatch, [ack, ack, ("close", 1011)], [early], [], answer=False)
    with stream("meritz", two, ("trades",)) as events:
        assert events.read(2) == StreamGap("connection_lost")
        assert fails(events.read, 2).detail == "topic: NotSubscribed"
    assert len(server.links) == 2


@pytest.mark.parametrize("broker", ["kiwoom", "meritz"])
@pytest.mark.parametrize("accepted", [True, False])
def test_quotes_wait_for_the_answer_to_their_subscription(broker, accepted, monkeypatch):
    if broker == "kiwoom":
        before, trade = [OK["LOGIN"]], real("0B", K_TRADE)
        answer = OK["REG"] if accepted else {"trnm": "REG", "return_code": 1, "return_msg": ""}
    else:
        before, trade = [], m_data("ohhts_stck_cntg", M_TRADE)
        answer = m_answer("ohhts_stck_cntg", "00000" if accepted else "WSC00110")
    good = [*before, OK["REG"] if broker == "kiwoom" else m_answer("ohhts_stck_cntg"), ("close", 1011)]
    server = Server(monkeypatch, good, [*before, trade], answer=False)
    with stream(broker, channels=("trades",)) as events:
        assert events.read(2) == StreamGap("connection_lost")
        wait_for(lambda: events._held)
        assert events.read(0.05) is None  # Not confirmed, so not shown.
        server.links[1].script.append(answer)
        if accepted:
            assert isinstance(events.read(2), StreamTrade)
        else:
            assert fails(events.read, 2).reason.startswith("stream_")
        assert not events._held


def us_trade(kind, volume):
    return m_data(kind, {**M_US_TRADE, "cnqn": str(volume)}, "NY@BRK.B")


@pytest.mark.parametrize("confirmed", [1, 2])
@pytest.mark.parametrize("ending", ["accepted", "refused", "lost"])
def test_only_the_quotes_of_the_pending_feed_wait(confirmed, ending, monkeypatch):
    """Meritz has three feeds for the trades of one US share. They are confirmed one by one."""
    feeds = ["ohhts_exst_cntd", "ohhts_exst_cntg", "ohhts_exst_cnta"]
    acks = [m_answer(feed) for feed in feeds]
    done, pending = feeds[confirmed - 1], feeds[confirmed]
    server = Server(monkeypatch, [*acks, ("close", 1011)],
                    [*acks[:confirmed], us_trade(pending, 7), us_trade(done, 8)],
                    [*acks, us_trade(done, 9)], answer=False)
    gap = StreamGap("connection_lost")
    with stream("meritz", (("BRK.B", "BRK.B", "NYSE"),), ("trades",)) as events:
        assert events.read(2) == gap
        assert events.read(2).volume == 8  # Confirmed, although another feed of the share is not.
        assert events.read(0.05) is None
        script = server.links[1].script
        if ending == "accepted":
            script += acks[confirmed:]
            assert events.read(2).volume == 7
        elif ending == "refused":
            script.append(m_answer(pending, "WSC00110"))
            assert fails(events.read, 2).reason == "stream_session_limit"
        else:
            script.append(("close", 1006))
            assert events.read(2) == gap
            assert events.read(2).volume == 9


def test_quotes_without_an_answer_are_not_collected_forever(monkeypatch):
    monkeypatch.setattr(_stream, "HELD", 3)
    Server(monkeypatch, [OK["LOGIN"], *[real("0B", K_TRADE)] * 4], answer=False)
    assert fails(stream).reason == "stream_answer_unexpected"


def test_the_share_named_in_an_answer_may_be_the_right_one(monkeypatch):
    answer = m_answer("ohhts_stck_cntg")
    answer["header"]["tr_key"] = "005930"
    Server(monkeypatch, [answer], answer=False)
    stream("meritz", channels=("trades",)).close()


def test_reconnecting_is_limited(monkeypatch):
    lost = [real("0B", K_TRADE), ("close", 1006)]
    server = Server(monkeypatch, *[lost] * 9)
    with stream() as events:
        seen = [type(events.read(2)).__name__ for _ in range(8)]
        error = fails(events.read, 2)
    assert seen == ["StreamTrade", "StreamGap"] * 4 and len(server.links) == 4
    assert (type(error), error.reason) == (kt.TransportError, "stream_reconnect_failed")


def test_a_steady_connection_earns_new_attempts(monkeypatch):
    monkeypatch.setattr(_stream, "STEADY_S", 0.0)
    server = Server(monkeypatch, *[[("close", 1006)]] * 6)
    with stream() as events:
        with pytest.raises(kt.TransportError):
            for _ in range(20):
                events.read(2)
    assert len(server.links) == 6


def test_kiwoom_is_not_reopened_when_another_connection_took_over(monkeypatch):
    server = Server(monkeypatch, [real("0B", K_TRADE), ("close", 1000)], [])
    with stream() as events:
        assert events.read(2).volume == 3
        error = fails(events.read, 2)
    assert (type(error), error.reason) == (kt.BrokerUnavailable, "stream_closed_by_broker")
    assert recovery_hint(diagnose(error)) == "check_other_connections"
    assert len(server.links) == 1


def test_a_refusal_while_reconnecting_ends_the_stream(monkeypatch):
    server = Server(monkeypatch, [m_answer("ohhts_stck_cntg"), ("close", None)],
                    [m_answer("ohhts_stck_cntg", "WSC00110")], [], answer=False)
    with stream("meritz", channels=("trades",)) as events:
        assert events.read(2) == StreamGap("connection_lost")
        assert fails(events.read, 2).reason == "stream_session_limit"
    assert len(server.links) == 2


def test_a_failed_token_request_is_not_repeated(monkeypatch):
    server = Server(monkeypatch, [("close", 1006)], [], [])
    tokens = [TOKEN]

    def token():
        if tokens:
            return tokens.pop()
        asked.append(1)
        raise kt.TransportError("https_connect_failed", stage="token")

    asked = []
    with stream(token=token) as events:
        assert events.read(2) == StreamGap("connection_lost")
        error = fails(events.read, 2)
    assert (error.reason, error.stage, len(asked), len(server.links)) == ("https_connect_failed", "token", 1, 1)


def test_a_slow_reader_loses_the_oldest_events_visibly(monkeypatch):
    rows = [real("0B", {**K_TRADE, "15": f"+{n}"}) for n in range(1, 8)]
    Server(monkeypatch, rows)
    with stream(buffer=3) as events:
        deadline = time.monotonic() + 5
        while (events.last_received_at is None or len(events._buffer) + events._dropped < 7) and (
                time.monotonic() < deadline):
            time.sleep(0.005)
        assert events.read(2) == StreamGap("buffer_full", 4)
        assert [events.read(2).volume for _ in range(3)] == [5, 6, 7]
        assert events.read(0) is None


def test_a_lost_connection_stays_visible_when_the_buffer_overflows(monkeypatch):
    Server(monkeypatch, [real("0B", K_TRADE), ("close", 1006)], [real("0B", {**K_TRADE, "15": "+9"})])
    with stream(buffer=1) as events:
        deadline = time.monotonic() + 5
        while not (events._lost_gap and events._buffer) and time.monotonic() < deadline:
            time.sleep(0.005)
        assert events.read(2) == StreamGap("connection_lost", 1)
        assert events.read(2).volume == 9


def test_kiwoom_is_left_alone_when_the_takeover_happens_while_reconnecting(monkeypatch):
    server = Server(monkeypatch, [OK["LOGIN"], OK["REG"], ("close", 1006)], [("close", 1000)], [], answer=False)
    with stream() as events:
        assert events.read(2) == StreamGap("connection_lost")
        assert fails(events.read, 2).reason == "stream_closed_by_broker"
    assert len(server.links) == 2


# --- ending


def test_closing_ends_the_iteration_and_the_thread(monkeypatch):
    server = Server(monkeypatch, [real("0B", K_TRADE)])
    events = stream()
    seen = []
    reader = threading.Thread(target=lambda: seen.extend(events))
    reader.start()
    while not seen:
        time.sleep(0.005)
    events.close()
    events.close()
    reader.join(5)
    assert not reader.is_alive() and [event.volume for event in seen] == [3]
    assert events.closed and not events._thread.is_alive() and server.links[0].closed.is_set()
    assert fails(events.read).reason == "stream_closed"
    assert TOKEN not in repr(events)
    with pytest.raises(TypeError):
        events.__reduce_ex__(4)


def waiting_token(release, asked):
    """The first call answers at once. Later ones wait, as for a slow token request."""
    def token():
        if asked:
            asked.append(1)
            release.wait(5)
        else:
            asked.append(1)
        return TOKEN
    return token


def wait_for(condition):
    deadline = time.monotonic() + 5
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.002)
    assert condition()


def test_close_does_not_claim_an_end_that_has_not_come(monkeypatch):
    server = Server(monkeypatch, [("close", 1006)], [])
    monkeypatch.setattr(_stream, "CLOSE_S", 0.05)
    release, asked, ended = threading.Event(), [], []
    events = QuoteStream(plan_stream("kiwoom", "paper", KRX, BOTH), waiting_token(release, asked), buffer=9,
                         on_end=ended.append)._start()
    wait_for(lambda: len(asked) == 2)
    events.close()
    assert not events.closed and not ended and events._thread.is_alive()
    assert fails(events.read, 0).reason == "stream_closed"
    release.set()
    wait_for(lambda: events.closed)
    assert ended == [events] and len(server.links) == 1  # No connection after the close.


def test_the_place_is_kept_until_the_thread_has_ended(monkeypatch):
    server = Server(monkeypatch, [("close", 1006)], [])
    monkeypatch.setattr(_stream, "CLOSE_S", 0.05)
    release, asked = threading.Event(), []
    client, _ = open_client(monkeypatch)
    token = waiting_token(release, asked)
    monkeypatch.setattr(type(client), "_stream_token", lambda self: token())
    events = client.stream(["005930"])
    wait_for(lambda: len(asked) == 2)
    events.close()
    assert fails(client.stream, ["000660"]).reason == "stream_already_open"
    client.close()
    assert not events.closed and client._cleared
    release.set()
    wait_for(lambda: events.closed and not client._streams)
    assert len(server.links) == 1


def test_a_stream_starts_once(monkeypatch):
    server = Server(monkeypatch, [real("0B", K_TRADE)], [])
    with stream() as events:
        thread = events._thread
        assert fails(events._start).reason == "stream_already_open"
        assert events.read(2).volume == 3 and events._thread is thread
    assert len(server.links) == 1 and not thread.is_alive() and events.closed


def test_a_stream_closed_before_its_start_never_connects(monkeypatch):
    server, ended = Server(monkeypatch, []), []
    events = QuoteStream(plan_stream("kiwoom", "paper", KRX, BOTH), lambda: TOKEN, buffer=9, on_end=ended.append)
    events.close()
    assert events.closed and fails(events._start).reason == "stream_closed"
    assert ended == [events] and not server.links


def test_no_free_thread_leaves_the_client_usable(monkeypatch):
    server = Server(monkeypatch, [])
    client, _ = open_client(monkeypatch)
    with monkeypatch.context() as broken:
        broken.setattr(threading.Thread, "start", lambda self: (_ for _ in ()).throw(RuntimeError("no thread")))
        error = fails(client.stream, ["005930"])
    assert (type(error), error.reason) == (kt.TransportError, "stream_failed")
    assert not client._streams and not server.links
    client.stream(["005930"]).close()
    client.close()
    assert client._cleared


def test_starting_and_closing_at_the_same_time(monkeypatch):
    for turn in range(60):
        server, ended = Server(monkeypatch, []), []
        events = QuoteStream(plan_stream("kiwoom", "paper", KRX, BOTH), lambda: TOKEN, buffer=9,
                             on_end=ended.append)
        closer = threading.Thread(target=lambda wait=turn % 6, it=events: (time.sleep(wait / 5000), it.close()))
        closer.start()
        try:
            events._start()
        except kt.ClientClosed:
            pass
        closer.join(5)
        events.close()
        assert events.closed and ended == [events] and len(server.links) <= 1
        assert events._thread is None or not events._thread.is_alive()


def test_a_finished_stream_holds_no_token(monkeypatch):
    secret = "".join(["synthetic", "-held-", "token"])  # Not a constant of this module.
    Server(monkeypatch, [OK["LOGIN"], OK["REG"], ("close", 1006)],
           [{"trnm": "LOGIN", "return_code": 8005, "return_msg": "x"}], answer=False)
    events = stream(token=[secret].__getitem__(0).__str__)
    assert events.read(2) == StreamGap("connection_lost")
    wait_for(lambda: events.closed)
    seen, todo = set(), [events]
    while todo:
        thing = todo.pop()
        if id(thing) in seen or isinstance(thing, (type, types.ModuleType, types.FunctionType)):
            continue
        seen.add(id(thing))
        assert not (type(thing) is str and secret in thing), "the token is still held"
        todo += gc.get_referents(thing)
    assert len(seen) > 20
    assert fails(events.read, 0).reason == "stream_sign_in_refused"


@pytest.mark.parametrize("timeout", [-1, float("nan"), "1", True])
def test_a_wrong_timeout_is_refused(timeout, monkeypatch):
    Server(monkeypatch, [])
    with stream() as events, pytest.raises(ValueError):
        events.read(timeout)


# --- the client


@pytest.fixture(autouse=True)
def _no_rest(monkeypatch):
    monkeypatch.setattr(kt.BrokerClient, "_rest", lambda self, seconds: None)


def open_client(monkeypatch, broker="kiwoom"):
    """A client whose ordinary requests are replaced. Returns the client and what it asked for."""
    if broker == "kiwoom":
        client = kiwoom_client()
    else:
        client = kt.connect("meritz", environment="live", credentials=meritz_keys(), allow_network=True,
                            accept_unverified=True)
    asked = []
    cls = type(client)
    monkeypatch.setattr(cls, "fetch_ticker", lambda self, symbol, venue="KRX": asked.append((symbol, venue)))
    monkeypatch.setattr(cls, "_us_listing", lambda self, symbol, end: (
        asked.append((symbol, "US")) or (symbol.replace(".B", "b"), "NYSE", True)))
    monkeypatch.setattr(cls, "_stream_token", lambda self: TOKEN)
    return client, asked


def test_the_client_checks_each_share_then_subscribes(monkeypatch):
    server = Server(monkeypatch, [real("FE", K_US_TRADE, "BRKb", stexTp="NY")])
    client, asked = open_client(monkeypatch)
    with client.stream(["BRK.B", "KO"], venue="US", channels=("trades",)) as events:
        assert events.read(2).symbol == "BRK.B"
        assert asked == [("BRK.B", "US"), ("KO", "US")]
        assert json.loads(server.links[0].sent[1])["data"] == [
            {"item": [{"jmcode": "BRKb", "stex_tp": "NY"}, {"jmcode": "KO", "stex_tp": "NY"}], "type": ["FE"]}]


def answers(https, listed=("BRKb", "KO"), before=lambda api: None, connecting=lambda: None):
    """A fake HTTPS side of Kiwoom. Returns the list that the names of all requests go to."""
    def answer(api, code):
        if api == "usa10098":
            rows = [{"stk_cd": code, "stex_tp": "NY"}] if code in listed else []
            return us.reply({"return_code": 0, "return_msg": "", "list": rows}, api)
        if api == "usa20100":
            return us.reply({**us.QUOTE, "stk_cd": code, "stex_tp": "NY"}, api)
        return us.reply({**QUOTE_BODIES["kiwoom"], "stk_cd": code}, api)

    asked = []

    def connect(*_args, **_kwargs):
        conn = MagicMock()

        def request(method, path, body=None, headers=None):
            api = {name.lower(): value for name, value in headers.items()}.get("api-id", "token")
            asked.append(api)
            before(api)
            reply = us.token() if api == "token" else answer(api, json.loads(body)["stk_cd"])
            conn.getresponse.return_value = reply.getresponse.return_value

        conn.request.side_effect = request
        conn.connect.side_effect = connecting
        return conn

    https.side_effect = connect
    return asked


@pytest.mark.parametrize("venue,symbols,lookups", [
    ("US", ["BRK.B", "KO"], ["usa10098"] * 3), ("NYSE", ["BRKb", "KO"], ["usa20100"] * 2),
    ("KRX", ["005930", "000660"], ["ka10001"] * 2)])
def test_shares_are_checked_with_the_usual_spacing_and_token(venue, symbols, lookups, https, monkeypatch):
    """KRX and US requests have separate spacing. Waiting for the wrong one refused the second share."""
    if venue == "KRX":
        pytest.importorskip("_ktradelink_native")  # Decodes the KRX quote.
    policy, rests = _pacing._policy, []
    monkeypatch.setattr(kt.BrokerClient, "_rest", lambda self, seconds: rests.append(seconds))
    monkeypatch.setattr(_pacing, "_policy", lambda *args: (policy(*args)[0], 60))
    asked = answers(https)
    server = Server(monkeypatch, [])
    with us.client(rate_limit=True) as client:
        client.stream(symbols, venue=venue).close()
    assert asked == ["token", *lookups] and rests == [1.2]
    login = json.loads(server.links[0].sent[0])
    assert login["trnm"] == "LOGIN" and login["token"]


def test_kiwoom_keeps_one_stream_and_closing_the_client_ends_it(monkeypatch):
    Server(monkeypatch, [], [])
    client, _ = open_client(monkeypatch)
    first = client.stream(["005930"])
    assert fails(client.stream, ["000660"]).reason == "stream_already_open"
    first.close()
    second = client.stream(["000660"])
    client.close()
    assert second.closed and fails(client.stream, ["005930"]).reason == "client_closed"


def test_meritz_keeps_two_streams(monkeypatch):
    Server(monkeypatch, [], [])
    client, _ = open_client(monkeypatch, "meritz")
    with client, client.stream(["005930"]), client.stream(["000660"]):
        assert fails(client.stream, ["035720"]).reason == "stream_already_open"


def test_a_failed_opening_frees_the_place(monkeypatch):
    Server(monkeypatch, kt.TransportError("stream_connect_failed", stage="stream"), [])
    client, _ = open_client(monkeypatch)
    with client:
        assert fails(client.stream, ["005930"]).reason == "stream_connect_failed"
        client.stream(["005930"]).close()


@pytest.mark.parametrize("symbols,options,reason", [
    ("005930", {}, "invalid_stream_options"), ([], {}, "invalid_stream_options"),
    (["005930", "005930"], {}, "invalid_stream_options"), ([5930], {}, "invalid_stream_options"),
    (["005930"], {"channels": ()}, "invalid_stream_options"),
    (["005930"], {"channels": ("trades", "trades")}, "invalid_stream_options"),
    (["005930"], {"channels": ("orders",)}, "invalid_stream_options"),
    (["005930"], {"channels": ["trades"]}, "invalid_stream_options"),
    (["005930"], {"buffer": 0}, "invalid_stream_options"), (["005930"], {"buffer": True}, "invalid_stream_options"),
    (["005930"], {"venue": "SOR"}, "venue_not_supported"), (["KO"], {}, "symbol_must_be_six_uppercase_alphanumerics"),
    (["ko"], {"venue": "US"}, "invalid_us_symbol"),
    ([f"{n:06}" for n in range(51)], {}, "too_many_stream_subscriptions")])
def test_a_wrong_selection_is_refused_before_anything_is_sent(symbols, options, reason, monkeypatch):
    server = Server(monkeypatch, [])
    client, asked = open_client(monkeypatch)
    with client:
        assert fails(client.stream, symbols, **options).reason == reason
    assert not asked and not server.links


def test_changing_the_list_later_changes_nothing(monkeypatch):
    server = Server(monkeypatch, [])
    client, asked = open_client(monkeypatch, "meritz")
    symbols = ["005930"]
    checked = type(client).fetch_ticker

    def fetch(self, symbol, **options):
        if len(symbols) == 1:
            symbols.extend(f"{number:06}" for number in range(10, 20))
        return checked(self, symbol, **options)

    monkeypatch.setattr(type(client), "fetch_ticker", fetch)
    client.stream(symbols).close()
    client.close()
    assert len(symbols) == 11 and len(server.links[0].sent) == 2


def test_meritz_counts_three_feeds_for_us_trades(monkeypatch):
    Server(monkeypatch, [])
    client, asked = open_client(monkeypatch, "meritz")
    with client:
        assert fails(client.stream, [f"A{c}" for c in "ABCDEF"], venue="US").reason == "too_many_stream_subscriptions"
        assert not asked
        client.stream([f"A{c}" for c in "ABCDE"], venue="US").close()


def test_other_brokers_and_a_closed_network_are_refused(monkeypatch):
    server = Server(monkeypatch, [])
    with kt.connect("ls", environment="live", credentials=kt.Credentials("k", "s")) as client:
        assert fails(client.stream, ["005930"]).reason == "stream_not_enabled"
    with kt.connect("kiwoom", environment="paper", credentials=kt.Credentials("k", "s")) as client:
        assert fails(client.stream, ["005930"]).reason == "network_not_enabled"
    assert not server.links


# --- asyncio


def test_the_async_engine_streams(monkeypatch):
    server = Server(monkeypatch, [real("0B", K_TRADE), real("0B", {**K_TRADE, "15": "+9"})], [])
    monkeypatch.setattr(kt.BrokerClient, "fetch_ticker", lambda self, symbol, venue="KRX": None)
    monkeypatch.setattr(kt.BrokerClient, "_stream_token", lambda self: TOKEN)

    async def main():
        async with AsyncBrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", credentials=kt.Credentials("k", "s"), allow_network=True,
                              accept_unverified=True)
            async with await engine.stream("kiwoom", ["005930"]) as events:
                seen = [(await events.read(2)).volume]
                async for event in events:
                    seen.append(event.volume)
                    break
                assert seen == [3, 9] and await events.read(0.01) is None
                assert not events.closed and events.last_received_at and events.ignored == 0
            assert events.closed
            with pytest.raises(kt.ClientClosed):
                await events.read()
            assert [event async for event in events] == []

    asyncio.run(asyncio.wait_for(main(), 20))
    assert len(server.links) == 1


def async_engine(monkeypatch):
    monkeypatch.setattr(kt.BrokerClient, "_stream_token", lambda self: TOKEN)
    engine = AsyncBrokerEngine(environment="paper")

    def add():
        engine.add_broker("kiwoom", credentials=kt.Credentials("k", "s"), allow_network=True,
                          accept_unverified=True)
        return engine._engine._clients["kiwoom"]

    return engine, add


async def until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.002)


def test_cancelling_during_the_share_check_makes_no_connection(monkeypatch):
    """A connection would throw out another program that uses the Kiwoom account."""
    server, asked, release = Server(monkeypatch, []), threading.Event(), threading.Event()
    monkeypatch.setattr(kt.BrokerClient, "fetch_ticker",
                        lambda self, symbol, venue="KRX": asked.set() or release.wait(5))

    async def main():
        engine, add = async_engine(monkeypatch)
        async with engine:
            client = add()
            opening = asyncio.ensure_future(engine.stream("kiwoom", ["005930"]))
            await until(asked.is_set)
            opening.cancel()
            with pytest.raises(asyncio.CancelledError):
                await opening
            release.set()
            await until(lambda: not client._streams)
            await asyncio.sleep(0.05)
            assert not server.links

    asyncio.run(asyncio.wait_for(main(), 20))


@pytest.mark.parametrize("held,symbol,venue,sent", [
    ("usa10098", "BRK.B", "US", ["token", "usa10098"]), ("token", "KO", "NYSE", ["token"]),
    ("pacing", "KO", "US", [])])
def test_cancelling_stops_every_request_not_yet_sent(held, symbol, venue, sent, https, monkeypatch):
    server, reached, release = Server(monkeypatch, []), threading.Event(), threading.Event()

    def hold(api):
        if api == held:
            reached.set()
            release.wait(5)

    asked = answers(https, before=hold)

    async def main():
        async with AsyncBrokerEngine(environment="paper") as engine:
            engine.add_broker("kiwoom", credentials=kt.Credentials("k", "s"), allow_network=True,
                              accept_unverified=True)
            client = engine._engine._clients["kiwoom"]
            if held == "pacing":  # The exchange is known, and the stream's own thread needs a token.
                client._us_listings["KO"] = (time.monotonic_ns() + 10**15, "KO", "NYSE")
                allows = type(client._transport).allows

                def slow(self, *args, **options):
                    if threading.current_thread().name != "ktradelink-stream" or release.is_set():
                        return allows(self, *args, **options)
                    reached.set()
                    return False

                monkeypatch.setattr(type(client._transport), "allows", slow)
            opening = asyncio.ensure_future(engine.stream("kiwoom", [symbol], venue=venue))
            await until(reached.is_set)
            opening.cancel()
            with pytest.raises(asyncio.CancelledError):
                await opening
            release.set()
            await until(lambda: not client._streams and not engine._pending)
            assert asked == sent and not server.links
            monkeypatch.setattr(_pacing, "_policy", lambda *args: ("free", 0))
            await engine.fetch_ticker("kiwoom", "KO", venue="NYSE")  # Later requests are not stopped.
            assert asked[-1] == "usa20100"

    asyncio.run(asyncio.wait_for(main(), 20))


class Pause:
    """Holds the ``at``-th call of a step of the HTTPS sender, before it or when it is done."""

    def __init__(self, at):
        self.at, self.calls, self.reached, self.release = at, 0, threading.Event(), threading.Event()

    def __call__(self):
        self.calls += 1
        if self.calls == self.at:
            self.reached.set()
            self.release.wait(5)

    def patch(self, monkeypatch, name, *, done=False):
        step = getattr(HttpsTransport, name)

        def held(sender, *args, **options):
            if not done:
                self()
            result = step(sender, *args, **options)
            if done:
                self()
            return result

        monkeypatch.setattr(HttpsTransport, name, held)


@pytest.mark.parametrize("timed", [True, False])
@pytest.mark.parametrize("step", ["_connect", "_open_https", "connect", "_admit_write", "_checked_binding_time"])
@pytest.mark.parametrize("venue,at,sent", [
    ("NYSE", 1, []), ("NYSE", 2, ["token"]), ("US", 1, []), ("US", 2, ["token"])])
def test_cancelling_inside_the_sender_stops_what_follows(venue, at, sent, step, timed, https, monkeypatch):
    # The binding is checked before connecting, after it, and last before the write.
    pause, connected = Pause(at * 3 if step == "_checked_binding_time" else at), []
    server = Server(monkeypatch, [])
    asked = answers(https, connecting=lambda: connected.append(1) or (pause() if step == "connect" else None))
    if step != "connect":
        pause.patch(monkeypatch, step, done=step == "_open_https")  # Made, but not connected yet.
    errors = []

    def attempt(client, opening):
        try:
            client._open_stream(opening, ["KO"], CHANNELS, venue, 10)
        except kt.KTradeLinkError as error:
            errors.append(error)

    with us.client(rate_limit=True, deadline_ms=10_000 if timed else None) as client:
        opening = _stream.Opening()
        worker = threading.Thread(target=attempt, args=(client, opening))
        worker.start()
        assert pause.reached.wait(5)
        opening.cancel()
        pause.release.set()
        worker.join(5)
        assert not worker.is_alive() and not client._streams
    assert asked == sent and not server.links
    assert len(connected) == at - (step in ("_connect", "_open_https"))
    assert [(type(error), error.reason, error.delivery) for error in errors] == [
        (kt.ClientClosed, "stream_closed", kt.DeliveryState.NOT_SENT)]


@pytest.mark.parametrize("timed", [True, False])
def test_closing_a_stream_inside_its_token_request_stops_the_write(timed, https, monkeypatch):
    """The stream's own thread asks for the token here."""
    server, asked = Server(monkeypatch, []), answers(https)
    monkeypatch.setattr(kt.BrokerClient, "_stream_listing", lambda self, symbol, venue: (symbol, symbol, "NYSE"))
    pause = Pause(1)
    pause.patch(monkeypatch, "_admit_write")
    with us.client(rate_limit=True, deadline_ms=10_000 if timed else None) as client:
        opening = _stream.Opening()
        worker = threading.Thread(target=lambda: fails(client._open_stream, opening, ["KO"], CHANNELS, "US", 10))
        worker.start()
        assert pause.reached.wait(5)
        opening.cancel()
        pause.release.set()
        worker.join(5)
        assert not worker.is_alive() and not client._streams
    assert not asked and not server.links


def test_the_event_loop_goes_on_while_the_engine_closes(monkeypatch):
    server = Server(monkeypatch, [("close", 1006)], [])
    release, asked = threading.Event(), []
    monkeypatch.setattr(kt.BrokerClient, "fetch_ticker", lambda self, symbol, venue="KRX": None)

    async def main():
        engine, add = async_engine(monkeypatch)
        token = waiting_token(release, asked)
        monkeypatch.setattr(kt.BrokerClient, "_stream_token", lambda self: token())
        async with engine:
            client = add()
            events = await engine.stream("kiwoom", ["005930"])
            await until(lambda: len(asked) == 2)
            started = time.monotonic()
            asyncio.get_running_loop().call_later(0.05, release.set)
            await engine.aclose()
            assert release.is_set() and time.monotonic() - started < 2
            assert events.closed and client._cleared and len(server.links) == 1

    asyncio.run(asyncio.wait_for(main(), 20))


def test_closing_the_engine_reports_a_cancellation_and_does_not_wait_forever(monkeypatch):
    Server(monkeypatch, [("close", 1006)], [])
    monkeypatch.setattr("ktradelink.async_engine.CLOSE_S", 0.1)
    release, asked = threading.Event(), []
    monkeypatch.setattr(kt.BrokerClient, "fetch_ticker", lambda self, symbol, venue="KRX": None)

    async def main():
        engine, add = async_engine(monkeypatch)
        token = waiting_token(release, asked)
        monkeypatch.setattr(kt.BrokerClient, "_stream_token", lambda self: token())
        async with engine:
            add()
            events = await engine.stream("kiwoom", ["005930"])
            await until(lambda: len(asked) == 2)
            closing = asyncio.ensure_future(engine.aclose())
            await asyncio.sleep(0.02)
            closing.cancel()
            with pytest.raises(asyncio.CancelledError):
                await closing
            assert not events.closed and engine.closed
            release.set()
            await until(lambda: events.closed)

    asyncio.run(asyncio.wait_for(main(), 20))


def test_cancelling_while_waiting_for_an_answer_closes_the_connection(monkeypatch):
    server = Server(monkeypatch, [], answer=False)
    monkeypatch.setattr(kt.BrokerClient, "fetch_ticker", lambda self, symbol, venue="KRX": None)

    async def main():
        engine, add = async_engine(monkeypatch)
        async with engine:
            client = add()
            opening = asyncio.ensure_future(engine.stream("kiwoom", ["005930"]))
            await until(lambda: server.links and server.links[0].sent)
            opening.cancel()
            with pytest.raises(asyncio.CancelledError):
                await opening
            await until(lambda: not client._streams)
            assert server.links[0].closed.is_set() and len(server.links[0].sent) == 1

    asyncio.run(asyncio.wait_for(main(), 20))


def test_a_paused_event_loop_gets_one_wakeup_and_loses_nothing(monkeypatch):
    Server(monkeypatch, [])
    trade = StreamTrade("005930", "KRX", "kiwoom", Decimal(1), 1, 1, None, None, "09:00:00", None, 1)

    async def main():
        plain = await asyncio.to_thread(stream, buffer=3)
        async with _stream.AsyncQuoteStream(plain) as events:
            loop, queued = asyncio.get_running_loop(), []
            real_call = loop.call_soon_threadsafe
            monkeypatch.setattr(loop, "call_soon_threadsafe",
                                lambda call, *args: queued.append(call) or real_call(call, *args))
            waiting = [asyncio.ensure_future(events.read(5)) for _ in range(2)]
            await asyncio.sleep(0.01)
            for _ in range(10_000):  # This loop runs no callback meanwhile.
                plain._push(trade)
            assert len(queued) == 1
            assert await asyncio.gather(*waiting) == [StreamGap("buffer_full", 9_997), trade]
            assert [await events.read(0), await events.read(0), await events.read(0)] == [trade, trade, None]
            last = asyncio.ensure_future(events.read())
            await asyncio.sleep(0.01)
            await asyncio.to_thread(plain._push, trade)
            assert await last == trade
            ending = asyncio.ensure_future(events.read())
            await asyncio.sleep(0.01)
            await asyncio.to_thread(plain.close)
            with pytest.raises(kt.ClientClosed):
                await ending

    asyncio.run(asyncio.wait_for(main(), 20))


def test_the_plain_stream_also_works_where_a_loop_is_running(monkeypatch):
    """As in a notebook. The stream has its own loop in its own thread."""
    Server(monkeypatch, [real("0B", K_TRADE)])

    async def main():
        with stream() as events:
            return events.read(2).volume

    assert asyncio.run(main()) == 3


# --- the real library against a local server


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("openssl is not installed")
    folder = tmp_path_factory.mktemp("tls")
    cert, key = folder / "cert.pem", folder / "key.pem"
    done = subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj",
                           "/CN=localhost", "-addext", "subjectAltName=DNS:localhost", "-keyout", str(key),
                           "-out", str(cert)], capture_output=True, timeout=60)
    if done.returncode:
        pytest.skip("openssl could not make a certificate")
    return cert, key


@pytest.fixture
def local(certificate, monkeypatch):
    pytest.importorskip("websockets")
    from websockets.sync.server import serve
    servers = []
    # The server listens at 127.0.0.1. Windows lists ::1 first and takes two seconds to be refused there.
    look_up = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *args, **options: look_up(
        "127.0.0.1" if host == "localhost" else host, *args, **options))

    def start(handler, **options):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*certificate)
        server = serve(handler, "localhost", 0, ssl=context, **options)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append((server, thread))
        return server.socket.getsockname()[1]

    yield start
    for server, thread in servers:
        server.shutdown()
        thread.join(5)


def trust(monkeypatch, certificate):
    monkeypatch.setattr(_stream, "_tls", lambda: ssl.create_default_context(cafile=str(certificate[0])))


def test_a_real_connection_over_tls(local, certificate, monkeypatch, caplog):
    trust(monkeypatch, certificate)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    seen = []

    def handler(ws):
        seen.append((ws.request.path, json.loads(ws.recv())["trnm"]))
        ws.send(json.dumps(OK["LOGIN"]))
        ws.recv()
        ws.send(json.dumps(OK["REG"]))
        ws.send('{"trnm":"PING"}')
        seen.append(ws.recv())
        ws.send(json.dumps(real("0B", K_TRADE)))
        ws.close(1000, "Bye")

    port = local(handler)
    plan = plan_stream("kiwoom", "paper", KRX, BOTH)
    plan = type(plan)("kiwoom", "localhost", port, plan.path, plan.topics)
    with caplog.at_level("DEBUG"):
        with QuoteStream(plan, lambda: TOKEN, buffer=10, on_end=lambda _: None)._start() as events:
            assert events.read(5).volume == 3
            assert fails(events.read, 5).reason == "stream_closed_by_broker"
    assert seen == [("/api/dostk/websocket", "LOGIN"), '{"trnm":"PING"}']
    # The test server's own log is not the library's.
    assert not [r for r in caplog.records if r.name != "websockets.server" and TOKEN in r.getMessage()]
    assert not [r for r in caplog.records if r.name in ("websockets.client", "ktradelink.stream")]


def test_closing_interrupts_a_quiet_real_connection(local, certificate, monkeypatch):
    trust(monkeypatch, certificate)

    def handler(ws):
        for answer in OK.values():
            ws.recv()
            ws.send(json.dumps(answer))
        for _ in ws:
            pass

    plan = plan_stream("kiwoom", "paper", KRX, BOTH)
    plan = type(plan)("kiwoom", "localhost", local(handler), plan.path, plan.topics)
    events = QuoteStream(plan, lambda: TOKEN, buffer=10, on_end=lambda _: None)._start()
    assert events.read(0.05) is None
    started = time.monotonic()
    events.close()
    assert time.monotonic() - started < 4 and not events._thread.is_alive()


def test_an_untrusted_certificate_is_refused_before_the_token_is_sent(local):
    received = []
    port = local(lambda ws: received.append(ws.recv()))
    error = fails(connect_once, port, "/websocket")
    assert (error.reason, error.stage) == ("tls_handshake_failed", "stream") and not received


@pytest.mark.parametrize("status", [302, 404])
def test_a_redirect_or_wrong_path_is_not_followed(status, local, certificate, monkeypatch):
    trust(monkeypatch, certificate)
    asked = []

    def refuse(ws, request):
        asked.append(request.path)
        response = ws.respond(status, "no")
        if status == 302:
            response.headers["Location"] = "/elsewhere"
        return response

    port = local(lambda ws: None, process_request=refuse)
    error = fails(connect_once, port, "/websocket")
    assert error.reason == "stream_refused_by_broker" and asked == ["/websocket"]
    assert error.detail == f"status: {status}"


def refusing(local, status, asked):
    """The first connection works and is dropped. The later ones get ``status``."""
    def handler(ws):
        for answer in OK.values():
            ws.recv()
            ws.send(json.dumps(answer))
        ws.close(1012)

    def answer(ws, request):
        asked.append(status)
        return None if len(asked) == 1 else ws.respond(status, "no")

    return local(handler, process_request=answer)


def local_stream(port):
    plan = plan_stream("kiwoom", "paper", KRX, BOTH)
    return QuoteStream(type(plan)("kiwoom", "localhost", port, plan.path, plan.topics), lambda: TOKEN, buffer=9,
                       on_end=lambda _: None)._start()


@pytest.mark.parametrize("status,cls,reason,times", [
    (401, kt.AuthenticationError, "stream_sign_in_refused", 2), (403, kt.AuthenticationError, "stream_sign_in_refused", 2),
    (404, kt.BrokerRejected, "stream_refused_by_broker", 2), (429, kt.RateLimitExceeded, "http_rate_limited", 2),
    (503, kt.TransportError, "stream_reconnect_failed", 4)])
def test_only_a_server_error_is_followed_by_another_attempt(
        status, cls, reason, times, local, certificate, monkeypatch):
    trust(monkeypatch, certificate)
    monkeypatch.setattr(_stream, "BACKOFF_S", (0.0, 0.0, 0.0))
    asked = []
    with local_stream(refusing(local, status, asked)) as events:
        assert events.read(5) == StreamGap("connection_lost")
        error = fails(events.read, 5)
    assert (type(error), error.reason, len(asked)) == (cls, reason, times)
    assert status == 503 or error.detail == f"status: {status}"


@pytest.fixture
def raw(certificate, monkeypatch):
    """A TLS server that sends fixed bytes to each connection and then closes it."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*certificate)
    listener, seen, done, threads = socket.create_server(("127.0.0.1", 0)), [], threading.Event(), []
    listener.settimeout(0.1)  # Closing it does not wake a thread that waits in accept().
    look_up = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *args, **options: look_up(
        "127.0.0.1" if host == "localhost" else host, *args, **options))

    def start(answer, wait):
        def serve():
            while not done.is_set():
                try:
                    plain, _ = listener.accept()
                    with context.wrap_socket(plain, server_side=True) as peer:
                        seen.append(peer.recv(4096))
                        peer.sendall(answer)
                        done.wait(wait)
                except OSError:
                    pass

        threads.append(threading.Thread(target=serve, daemon=True))
        threads[0].start()
        return listener.getsockname()[1]

    yield start, seen
    done.set()
    threads[0].join(5)
    listener.close()
    assert not threads[0].is_alive()


def cut(status):
    return f"HTTP/1.1 {status} no\r\nContent-Length: 32\r\n\r\nabc".encode()


@pytest.mark.parametrize("answer,wait,reason,detail,times", [
    (cut(401), 0, "stream_sign_in_refused", "status: 401", 1), (cut(403), 0, "stream_sign_in_refused", "status: 403", 1),
    (cut(429), 0, "http_rate_limited", "status: 429", 1), (cut(429), 1, "http_rate_limited", "status: 429", 1),
    (b"HTTP/1.1 404 no\r\nbroken", 0, "stream_refused_by_broker", "status: 404", 1),
    (cut(503), 0, "stream_reconnect_failed", None, 3), (b"", 0, "stream_reconnect_failed", None, 3),
    (b"HTTP/1.1 101 ok\r\nUpgr", 0, "stream_reconnect_failed", None, 3),
    (b"HTTP/1.1 101 ok\r\nbroken\r\n\r\n", 0, "stream_message_invalid", "handshake: InvalidEnvelope", 1),
    (b"HTTP/1.1 101 ok\r\n\r\n", 0, "stream_message_invalid", "handshake: InvalidEnvelope", 1),
    (b"HTTP/1", 0, "stream_message_invalid", "handshake: InvalidEnvelope", 1),
    (b"220 mail ready\r\n", 0, "stream_message_invalid", "handshake: InvalidEnvelope", 1)])
def test_an_incomplete_refusal_is_still_a_refusal(answer, wait, reason, detail, times, raw, certificate, monkeypatch):
    pytest.importorskip("websockets")
    start, seen = raw
    port, connect = start(answer, wait), _stream.open_link
    trust(monkeypatch, certificate)
    monkeypatch.setattr(_stream, "CONNECT_S", 0.5 if wait else 5.0)
    Server(monkeypatch, [("close", 1011)])
    first = [_stream.open_link]
    monkeypatch.setattr(_stream, "open_link", lambda host, _, path: (
        first.pop()(host, _, path) if first else connect("localhost", port, path)))
    with stream() as events:
        assert events.read(5) == StreamGap("connection_lost")
        error = fails(events.read, 5)
    assert (error.reason, error.detail, len(seen)) == (reason, detail, times)
    assert not any(TOKEN.encode() in request for request in seen)


@pytest.mark.parametrize("message,detail", [("x" * (2**20 + 1), "message: TooLarge"), (b"\xff\xfe", "message: InvalidFrame")])
def test_a_message_that_breaks_the_rules_is_final(message, detail, local, certificate, monkeypatch):
    trust(monkeypatch, certificate)
    monkeypatch.setattr(_stream, "BACKOFF_S", (0.0, 0.0, 0.0))
    opened = []

    def handler(ws):
        opened.append(1)
        for answer in OK.values():
            ws.recv()
            ws.send(json.dumps(answer))
        ws.send(message)
        for _ in ws:
            pass

    with local_stream(local(handler)) as events:
        error = fails(events.read, 5)
    assert (type(error), error.reason, error.detail) == (kt.ResponseSchemaError, "stream_message_invalid", detail)
    assert len(opened) == 1


def hold(monkeypatch, owner, name, at):
    """Pauses the stream's own thread before its ``at``-th call of ``name``."""
    pause, call = Pause(at), getattr(owner, name)

    def held(*args, **options):
        if threading.current_thread().name == "ktradelink-stream":
            pause()
        return call(*args, **options)

    monkeypatch.setattr(owner, name, held)
    return pause


@pytest.mark.parametrize("broker,step,at,frames", [
    ("kiwoom", "tls", 1, None), ("kiwoom", "handshake", 1, None),
    *((broker, step, at, at - 1) for broker in ("kiwoom", "meritz") for at in (1, 2)
      for step in ("covered", "encode", "write")),
    ("kiwoom", "ping", 1, 1), ("kiwoom", "ping write", 2, 1), ("kiwoom", "PING write", 2, 1),
    ("meritz", "PING write", 2, 1)])
def test_nothing_is_written_after_a_cancellation(broker, step, at, frames, local, certificate, monkeypatch):
    """The stream's loop is held between two steps, so only the flag can tell it about the cancellation."""
    trust(monkeypatch, certificate)
    from websockets.client import ClientProtocol
    asked, seen, codes, ended = [], [], [], threading.Event()

    def handler(ws):
        try:
            for text in ws:
                seen.append(text)
                root = json.loads(text)
                if "ping" in step.lower():
                    ws.send("PING" if "PING" in step else '{"trnm":"PING"}')
                else:
                    ws.send(json.dumps(OK[root["trnm"]] if "trnm" in root else m_answer(root["body"]["tr_cd"])))
        finally:
            codes.append(ws.close_code)
            ended.set()

    port = local(handler, process_request=lambda ws, request: asked.append(1))
    plan = plan_stream(broker, "paper" if broker == "kiwoom" else "live", KRX, BOTH)
    plan = type(plan)(broker, "localhost", port, plan.path, plan.topics)
    owner, name = {"tls": (_stream, "_tls"), "handshake": (ClientProtocol, "send_request"),
                   "covered": (_stream, "covered"), "encode": (_stream.json, "dumps"),
                   "ping": (_stream, "is_ping")}.get(step, (ClientProtocol, "send_text"))
    pause, errors = hold(monkeypatch, owner, name, at), []
    events = QuoteStream(plan, lambda: TOKEN, buffer=9, on_end=lambda _: None)
    opening = _stream.Opening()
    opening.attach(events)
    worker = threading.Thread(target=lambda: errors.append(fails(events._start)))
    worker.start()
    assert pause.reached.wait(5)
    opening.cancel()
    pause.release.set()
    worker.join(5)
    assert not worker.is_alive() and events.closed and errors[0].reason == "stream_closed"
    if frames is None:
        time.sleep(0.2)  # A request that did leave would have reached the server by now.
        assert not asked and not seen
    else:
        assert ended.wait(5) and len(seen) == frames and codes == [1000]


def test_a_second_stop_does_not_interrupt_the_closing(monkeypatch):
    server = Server(monkeypatch, [])
    closing, release, finished = threading.Event(), threading.Event(), []

    async def slow(link):
        closing.set()
        while not release.is_set():
            await asyncio.sleep(0.002)
        finished.append(link)

    monkeypatch.setattr(FakeLink, "close", slow)
    events = stream()
    events.request_stop()
    assert closing.wait(5)
    events.request_stop()
    time.sleep(0.02)
    release.set()
    events.close()
    assert events.closed and finished == server.links


def test_nothing_listening(unused_port=1):
    assert fails(connect_once, unused_port, "/websocket").reason == "stream_connect_failed"


def test_topics_are_plain_values():
    assert Topic("0B", "005930", None, "005930", "KRX", "trades") == plan_stream(
        "kiwoom", "paper", KRX, ("trades",)).topics[0]
