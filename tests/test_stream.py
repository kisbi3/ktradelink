"""ADR 0051. Real-time quotes. Synthetic values. The only server is a local one."""

import asyncio
import json
import shutil
import ssl
import subprocess
import threading
import time
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

import ktradelink as kt
from ktradelink import _pacing, _stream
from ktradelink._stream import QuoteStream, open_link
from ktradelink._stream_wire import Topic, is_ping, plan_stream, requests, subscriptions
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
        if self.pending:
            step = self.pending.pop(0)
        elif self.script:
            step = self.script.pop(0)
        else:
            while not self.closed.is_set():
                await asyncio.sleep(0.002)
            raise _stream._Lost(None)
        if type(step) is tuple:
            raise _stream._Lost(step[1])
        return step if type(step) is str else json.dumps(step)

    async def close(self):
        self.closed.set()


def stream(broker="kiwoom", listings=KRX, channels=BOTH, *, buffer=100, token=lambda: TOKEN, environment=None):
    plan = plan_stream(broker, environment or ("paper" if broker == "kiwoom" else "live"), listings, channels)
    return QuoteStream(plan, token, buffer=buffer, on_end=lambda _: None).start()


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
        ("LOGIN", {"trnm": "LOGIN", "token": TOKEN}),
        ("REG", {"trnm": "REG", "grp_no": "1", "refresh": "1",
                 "data": [{"item": ["005930", "000660"], "type": ["0B", "0D"]}]})]
    plan = plan_stream("kiwoom", "live", US, BOTH)
    assert (plan.host, plan.path) == ("api.kiwoom.com", "/api/us/websocket")
    assert requests(plan, TOKEN)[1][1]["data"] == [
        {"item": [{"jmcode": "BRKb", "stex_tp": "NY"}], "type": ["FE", "FT"]}]


def test_meritz_registers_one_feed_at_a_time():
    plan = plan_stream("meritz", "live", US, BOTH)
    assert (plan.host, plan.port, plan.path) == ("openapi.imeritz.com", 29443, "/websocket")
    kinds = ["ohhts_exst_cntd", "ohhts_exst_cntg", "ohhts_exst_cnta", "ohhts_exst_aspr"]
    assert requests(plan, TOKEN) == [
        (kind, {"header": {"token": f"Bearer {TOKEN}", "tr_type": "1"},
                "body": {"tr_cd": kind, "tr_key": "NY@BRKb"}}) for kind in kinds]
    assert [name for name, _ in requests(plan_stream("meritz", "live", KRX, BOTH), TOKEN)] == [
        "ohhts_stck_cntg", "ohhts_stck_aspr"]
    assert [subscriptions("meritz", us, BOTH) for us in (False, True)] == [2, 4]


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
                                "17:20:24", None, trade.received_at)
    assert (bought.side, bought.volume, bought.currency) == ("buy", 7, "KRW")
    assert type(book) is StreamBook and (book.time, book.timestamp) == ("17:20:24", None)
    assert len(book.bids) == len(book.asks) == 10
    assert book.bids[0] == OrderBookLevel(Decimal(100), 2) and book.asks[0] == OrderBookLevel(Decimal(101), 1)


def test_kiwoom_us_trade_keeps_the_callers_symbol_and_claims_no_side(monkeypatch):
    Server(monkeypatch, [real("FE", K_US_TRADE, "BRKb", stexTp="NY"), real("FT", k_book(), "BRKb", stexTp="NY")])
    with stream(listings=US) as events:
        trade, book = events.read(2), events.read(2)
    assert trade == StreamTrade("BRK.B", "NYSE", "kiwoom", Decimal("135.0700"), 25, 331, None, None, "03:20:00",
                                ms(2026, 12, 23, 8, 20), trade.received_at)
    assert (book.symbol, book.timestamp, trade.currency, book.currency) == ("BRK.B", None, "USD", "USD")


def test_meritz_trades_and_books(monkeypatch):
    Server(monkeypatch, [m_data("ohhts_stck_cntg", M_TRADE), m_data("ohhts_stck_aspr", m_book())])
    with stream("meritz") as events:
        trade, book = events.read(2), events.read(2)
    # The documented meaning of the code was contradicted, so it is passed on without a name.
    assert trade == StreamTrade("005930", "KRX", "meritz", Decimal(181100), 10, 99, None, "1", "17:23:00", None,
                                trade.received_at)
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


def test_a_book_out_of_order_is_refused(monkeypatch):
    Server(monkeypatch, [real("0D", {**k_book(), "42": "+101"})])
    with stream() as events:
        assert fails(events.read, 2).reason == "stream_message_invalid"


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
    ("kiwoom", [OK["LOGIN"], {"trnm": "REG", "return_code": 1, "return_msg": TOKEN}],
     kt.BrokerRejected, "stream_refused_by_broker", "return_code: 1"),
    ("kiwoom", [OK["REG"]], kt.ResponseSchemaError, "stream_answer_unexpected", None),
    ("kiwoom", [("close", 1000)], kt.TransportError, "stream_connection_lost", None),
    ("meritz", [m_answer("ohhts_stck_cntg", "WSC00110")], kt.RateLimitExceeded, "stream_session_limit",
     "rsp_cd: WSC00110"),
    ("meritz", [m_answer("ohhts_stck_cntg", "EGW00202")], kt.BrokerRejected, "stream_refused_by_broker",
     "rsp_cd: EGW00202"),
    ("meritz", [m_answer("ohhts_stck_cntg", TOKEN)], kt.BrokerRejected, "stream_refused_by_broker", None),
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
    listed = {"BRKb", "KO"}

    def answer(request):
        api, sent = request[1], request[2]
        code = sent["stk_cd"]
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
            sent = {name.lower(): value for name, value in headers.items()}
            asked.append(sent.get("api-id", "token"))
            reply = us.token() if asked[-1] == "token" else answer((path, asked[-1], json.loads(body)))
            conn.getresponse.return_value = reply.getresponse.return_value

        conn.request.side_effect = request
        return conn

    https.side_effect = connect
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
    (["005930"], {"venue": "NXT"}, "venue_not_supported"), (["KO"], {}, "symbol_must_be_six_uppercase_alphanumerics"),
    (["ko"], {"venue": "US"}, "invalid_us_symbol"),
    ([f"{n:06}" for n in range(51)], {}, "too_many_stream_subscriptions")])
def test_a_wrong_selection_is_refused_before_anything_is_sent(symbols, options, reason, monkeypatch):
    server = Server(monkeypatch, [])
    client, asked = open_client(monkeypatch)
    with client:
        assert fails(client.stream, symbols, **options).reason == reason
    assert not asked and not server.links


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


def test_the_async_engine_streams_and_a_cancelled_opening_leaves_nothing(monkeypatch):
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

            slow = threading.Event()
            monkeypatch.setattr(kt.BrokerClient, "fetch_ticker", lambda self, symbol, venue="KRX": slow.wait(5))
            opening = asyncio.ensure_future(engine.stream("kiwoom", ["005930"]))
            await asyncio.sleep(0.05)
            opening.cancel()
            with pytest.raises(asyncio.CancelledError):
                await opening
            slow.set()

    asyncio.run(asyncio.wait_for(main(), 20))
    assert len(server.links) == 2 and server.links[1].closed.is_set()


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
def local(certificate):
    pytest.importorskip("websockets")
    from websockets.sync.server import serve
    servers = []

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
        with QuoteStream(plan, lambda: TOKEN, buffer=10, on_end=lambda _: None).start() as events:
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
    events = QuoteStream(plan, lambda: TOKEN, buffer=10, on_end=lambda _: None).start()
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
    assert error.reason == "stream_connect_failed" and asked == ["/websocket"]
    assert status == 302 or error.detail == "status: 404"


def test_nothing_listening(unused_port=1):
    assert fails(connect_once, unused_port, "/websocket").reason == "stream_connect_failed"


def test_topics_are_plain_values():
    assert Topic("0B", "005930", None, "005930", "KRX", "trades") == plan_stream(
        "kiwoom", "paper", KRX, ("trades",)).topics[0]
