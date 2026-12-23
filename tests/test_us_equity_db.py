"""ADR 0043, DB. Answers have the published shapes with synthetic values. Every connection is a mock."""

import json
import time
from decimal import Decimal
from itertools import count

import pytest

import ktradelink as kt
from ktradelink._pacing import _policy
from ktradelink.models import OrderBookLevel, Ticker
from tests.test_kiwoom_bundle import failure
from tests.test_public_db_toss import DB_TOKEN, _db_client
from tests.test_public_fetch_ticker import body, connection
from tests.test_us_equity import daily, ms
from tests.test_us_equity import https as https  # noqa: PLC0414
from tests.test_us_equity_ls import SEPARATED, refused, reply

QUOTE = {"Sdpr": "202.0400", "Prpr": "201.4700", "Mxpr": "0.0000", "Llam": "0.0000", "Oprc": "200.5000",
         "PrprVrssOprcRate": "", "Hprc": "203.0000", "Lprc": "200.0000", "PrdyVrss": "-0.5700",
         "AcmlVol": "461734", "prdyVol": "5", "bidp1": "0.0000", "askp1": "0.0000"}
BLANK = {**QUOTE, "Sdpr": "0.0000", "Prpr": "0.0000", "Oprc": "0.0000", "AcmlVol": "0"}
BAR = {"Hour": "", "Prpr": "201.0000", "Oprc": "200.0000", "Hprc": "203.0000", "Lprc": "199.0000", "AcmlVol": "5"}
_TOKENS = count()  # The transport refuses a DB token that it has seen before.


def answer(out):
    return reply({"Out": out, "rsp_cd": "00000", "rsp_msg": "x"})


def unknown(code):
    return reply({"rsp_cd": code, "rsp_msg": "x"})


def book(depth=5, **changes):
    data = {}
    for rank in range(1, 6):
        used = rank <= depth
        data |= {f"Askp{rank}": f"{100 + rank}.5000" if used else "0.0000",
                 f"Bidp{rank}": f"{100 - rank}.2500" if used else "0.0000",
                 f"AskpRsqn{rank}": "25" if used and rank == 1 else "0", f"BidpRsqn{rank}": "0",
                 f"AskpRsqnIcdc{rank}": "-20"}
    return data | changes


def bars(*days, **changes):
    return answer([{**BAR, "Date": day, **changes} for day in days])


def client(https, *replies):
    https.side_effect = [reply({**DB_TOKEN, "access_token": f"SYNTHETIC_US_DB_{next(_TOKENS)}"}), *replies]
    return _db_client()


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr("ktradelink._pacing._policy", lambda *args: (args[2], 0))


def sent(conn):
    conn.request.assert_called_once()
    (method, path), options = conn.request.call_args.args[:2], conn.request.call_args.kwargs
    headers = {k.lower(): v for k, v in dict(options["headers"]).items()}
    assert (method, headers["content-type"]) == ("POST", "application/json; charset=utf-8")
    assert (headers["cont_yn"], headers["cont_key"]) == ("N", "")
    body = json.loads(options["body"])
    assert list(body) == ["In"]
    return path.removeprefix("/api/v1/quote/overseas-stock/"), body["In"]


def asked(code="FN"):
    return {"InputCondMrktDivCode": code, "InputIscd1": "NVDA"}


@pytest.mark.parametrize("venue,code", [("NASDAQ", "FN"), ("NYSE", "FY"), ("AMEX", "FA")])
def test_ticker(venue, code, https):
    quote = answer(QUOTE)
    ticker = client(https, quote).fetch_ticker("NVDA", venue=venue)
    assert sent(quote) == ("inquiry/price", asked(code))
    assert ticker == Ticker("NVDA", venue, "db", Decimal("201.47"), open=Decimal("200.5"), high=Decimal(203),
                            low=Decimal(200), volume=461734)
    assert (ticker.previous_close, ticker.currency) == (None, "USD")  # Sdpr is a base price.


@pytest.mark.parametrize("out,detail", [
    (BLANK, "Prpr: ZeroPrice"), ({**QUOTE, "Prpr": ""}, "Prpr: MissingField"),
    ({**QUOTE, "Prpr": "1,000"}, "Prpr: InvalidNumber"), ({**QUOTE, "AcmlVol": "1.5"}, "AcmlVol: InvalidNumber"),
    ([], "Out: MissingField"), (None, "Out: MissingField"),
])
def test_an_unclear_ticker_is_refused(out, detail, https):
    assert failure(client(https, answer(out)).fetch_ticker, "NVDA", venue="NASDAQ").detail == detail


@pytest.mark.parametrize("depth,limit,size", [(5, None, 5), (5, 2, 2), (5, 10, 5), (3, None, 3), (0, None, 0)])
def test_book_keeps_priced_ranks_without_size(depth, limit, size, https):
    quote = answer(book(depth))
    result = client(https, quote).fetch_order_book("NVDA", venue="NYSE", limit=limit)
    assert sent(quote) == ("inquiry/orderbook", asked("FY"))
    assert (len(result.asks), len(result.bids)) == (size, size)
    if size:
        assert result.asks[:2] == (OrderBookLevel(Decimal("101.5"), 25), OrderBookLevel(Decimal("102.5"), 0))
        assert result.bids[0] == OrderBookLevel(Decimal("99.25"), 0)


@pytest.mark.parametrize("change", [{"Askp1": "0.0000"}, {"Askp3": ""}, {"BidpRsqn1": ""}, {"Bidp2": "99.2500"}])
def test_a_broken_book_is_refused(change, https):
    error = failure(client(https, answer(book(**change))).fetch_order_book, "NVDA", venue="NASDAQ")
    assert error.reason == "quote_rejected_by_decoder"


def test_daily(https):
    quote = bars("20261222", "20261221", "20261215")
    result = daily(client(https, quote))
    assert sent(quote) == ("chart/day", asked() | {
        "InputOrgAdjPrc": "1", "InputDate1": "20261202", "InputDate2": "20261222"})
    assert [bar.session_date for bar in result] == ["2026-12-21", "2026-12-22"]
    last = result[-1]
    assert (last.timestamp, last.open, last.close, last.volume) == (ms("20261222"), Decimal(200), Decimal(201), 5)


@pytest.mark.parametrize("days,change,reason", [
    (["20261222", "20261217"], {}, "daily_coverage_unproven"), ([], {}, "daily_coverage_unproven"),
    (["20261223", "20261215"], {}, "daily_page_dates_invalid"),
    (["20261215", "20261215"], {}, "quote_rejected_by_decoder"),
    (["20261215"], {"Prpr": "0.0000"}, "quote_rejected_by_decoder"),
    (["20261215"], {"Oprc": ""}, "quote_rejected_by_decoder"),
])
def test_daily_problems(days, change, reason, https):
    assert failure(daily, client(https, bars(*days, **change))).reason == reason


@pytest.mark.parametrize("miss", [lambda: answer(BLANK), lambda: answer({**QUOTE, "Prpr": ""}),
                                  lambda: unknown("1887"), lambda: unknown("3053")])
@pytest.mark.parametrize("misses,code,venue", [(0, "FN", "NASDAQ"), (1, "FY", "NYSE"), (2, "FA", "AMEX")])
def test_us_asks_each_exchange_in_turn(miss, misses, code, venue, https):
    replies = [*(miss() for _ in range(misses)), answer(QUOTE), quote := answer(book())]
    assert client(https, *replies).fetch_order_book("NVDA", venue="US").venue == venue
    assert [sent(c) for c in replies[:-1]] == [
        ("inquiry/price", asked(c)) for c in ("FN", "FY", "FA")[:misses + 1]]
    assert sent(quote) == ("inquiry/orderbook", asked(code))


def test_us_remembers_the_exchange_for_a_day(monkeypatch, https):
    again = answer(QUOTE)
    session = client(https, answer(BLANK), answer(QUOTE), answer(QUOTE), bars("20261216"), again, answer(QUOTE))
    assert session.fetch_ticker("NVDA", venue="US").venue == "NYSE"
    assert [bar.venue for bar in daily(session, venue="US")] == ["NYSE"]
    again.request.assert_not_called()
    later = time.monotonic_ns() + 86_400_000_000_000
    monkeypatch.setattr("ktradelink._public_client.monotonic_ns", lambda: later)
    assert session.fetch_ticker("NVDA", venue="US").venue == "NASDAQ"
    assert sent(again) == ("inquiry/price", asked())


@pytest.mark.parametrize("answers,cls,reason", [
    ([lambda: answer(BLANK)] * 3, kt.InvalidSymbol, "us_symbol_not_found"),
    ([lambda: unknown("3053")] * 3, kt.InvalidSymbol, "us_symbol_not_found"),
    ([lambda: answer(BLANK), refused], kt.BrokerRejected, "quote_status_not_success"),
    ([refused], kt.BrokerRejected, "quote_status_not_success"),
    ([lambda: unknown("2679")], kt.BrokerRejected, "quote_status_not_success"),
    *(([lambda bad=bad: answer({**QUOTE, "Prpr": bad})], kt.ResponseSchemaError, "quote_rejected_by_decoder")
      for bad in ("garbage", "-2", True)),
    ([lambda: answer({"Oprc": "1"})], kt.ResponseSchemaError, "quote_rejected_by_decoder"),
    ([lambda: answer([])] * 3, kt.InvalidSymbol, "us_symbol_not_found"),
    ([lambda: answer("x")], kt.ResponseSchemaError, "quote_rejected_by_decoder"),
])
def test_an_unlisted_or_unclear_symbol(answers, cls, reason, https):
    error = failure(client(https, *(make() for make in answers)).fetch_ticker, "NVDA", venue="US")
    assert (type(error), error.reason, https.call_count) == (cls, reason, 1 + len(answers))


@pytest.mark.parametrize("symbol", SEPARATED)
@pytest.mark.parametrize("venue", ["US", "NYSE"])
def test_an_unpublished_spelling_is_never_sent(symbol, venue, https):
    session = client(https)
    for call in (session.fetch_ticker, session.fetch_order_book):
        assert failure(call, symbol, venue=venue).reason == "us_symbol_spelling_unverified"
    https.assert_not_called()


def test_published_pace():
    paths = ("inquiry/price", "inquiry/orderbook", "chart/day")
    assert [_policy("db", "live", "quote", f"/api/v1/quote/overseas-stock/{path}") for path in paths] == [
        ("us_quote", 500), ("us_quote", 500), ("us_chart", 250)]


@pytest.mark.parametrize("status,code,cls,reason", [
    (429, "IGW40013", kt.RateLimitExceeded, "http_rate_limited"),
    (429, "IGW00201", kt.RateLimitExceeded, "broker_rate_limit_exceeded"),
    (403, "IGW40013", kt.PermissionDenied, "http_forbidden"),
    (403, "IGW40342", kt.PermissionDenied, "broker_permission_denied"),
    (500, "IGW40013", kt.BrokerRejected, "broker_request_rejected"),
    (500, "IGW50005", kt.BrokerUnavailable, "http_server_error"),
    (500, "3053", kt.BrokerUnavailable, "http_server_error"),
    (200, None, kt.BrokerRejected, "broker_answered_with_web_page"),
])
def test_a_terminal_answer_ends_the_search_and_is_not_kept(status, code, cls, reason, https):
    bad = connection(status, b"<html>" if code is None else body({"rsp_cd": code, "rsp_msg": "x"}))
    session = client(https, bad, answer(QUOTE), answer(QUOTE))
    error = failure(session.fetch_ticker, "NVDA", venue="US")
    assert (type(error), error.reason, https.call_count) == (cls, reason, 2)
    assert session.fetch_ticker("NVDA", venue="US").venue == "NASDAQ"  # Asked again from the start.
    assert https.call_count == 4


@pytest.mark.parametrize("raw", [b'{"rsp_cd":"3053"', b'{"rsp_cd":"3053","rsp_cd":"3053"}',
                                 b'{"rsp_cd":"1887","x":NaN}', b""])
def test_a_malformed_refusal_is_not_an_unknown_symbol(raw, https):
    error = failure(client(https, connection(200, raw)).fetch_ticker, "NVDA", venue="US")
    assert (type(error), error.reason, https.call_count) == (
        kt.ResponseSchemaError, "quote_response_not_a_json_object", 2)


def test_a_token_rejected_with_a_throttle_ends_the_search_and_is_replaced(https):
    bad = connection(429, body({"rsp_cd": "IGW00123", "rsp_msg": "x"}))
    fresh = connection(data=body(DB_TOKEN | {"access_token": "SYNTHETIC-NEXT-TOKEN"}))
    session = client(https, bad, fresh, answer(QUOTE), answer(QUOTE))
    assert failure(session.fetch_ticker, "NVDA", venue="US").reason == "http_rate_limited"
    assert https.call_count == 2
    assert session.fetch_ticker("NVDA", venue="US").venue == "NASDAQ"
    assert https.call_count == 5


def test_an_unknown_symbol_at_a_named_exchange_is_a_refusal(https):
    assert failure(client(https, unknown("3053")).fetch_ticker, "NVDA", venue="NYSE").reason == \
        "quote_status_not_success"


@pytest.mark.parametrize("flag,more", [("Y", True), ("N", False), ("", False)])
def test_a_cut_page_is_not_taken_as_complete(flag, more, https):
    page = bars("20261222", "20261215")
    page.getresponse.return_value.getheader.side_effect = {"cont_yn": flag, "cont_key": "x"}.get
    session = client(https, page)
    if more:
        assert failure(daily, session).reason == "daily_more_pages_indicated"
    else:
        assert len(daily(session)) == 1
