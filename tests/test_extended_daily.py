"""ADR 0052. One call for the daily bars with later trades. Synthetic values, every connection is a mock."""

import json
from dataclasses import replace
from decimal import Decimal

import pytest

import ktradelink as kt
from ktradelink import _https_transport as wire
from ktradelink._credential_runtime import InMemoryTokenCache
from ktradelink._extended_daily import plan_extended_daily
from tests.test_https_transport import setup
from tests.test_meritz_reads import BAR, FRI_TO_MON, answer, ms, replies
from tests.test_meritz_reads import client as meritz
from tests.test_public_fetch_ohlcv import client as kiwoom
from tests.test_public_fetch_ohlcv import connection, token

NOW = 1798038000000  # 2026-12-24 in Seoul, before the synthetic token expires.


def row(day, **change):
    return {"dt": day, "open_pric": "+1010", "high_pric": "+1030", "low_pric": "-990", "cur_prc": "1000",
            "trde_qty": "5000000000", **change}


MONDAY, FRIDAY = row("20261221"), row("20261218", trde_qty="0")


BLANK = dict.fromkeys((*MONDAY, "trde_prica", "pred_pre", "upd_rt"), "")  # One such row means no bar.


def page(*rows, **root):
    return {"return_code": 0, "stk_cd": "005930", "stk_dt_pole_chart_qry": list(rows), **root}


@pytest.fixture
def ask(monkeypatch):
    """Read once at Kiwoom and return the result or the error, and the request."""
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: NOW)

    def ask(payload, *, symbol="005930", environment="paper", api_id="ka10081", flag="N", key="", **change):
        sent = connection(payload, api_id=api_id, flag=flag, key=key)
        queue = [token(), sent]
        monkeypatch.setattr("http.client.HTTPSConnection", lambda *args, **options: queue.pop(0))
        try:
            found = kiwoom(environment=environment).fetch_ohlcv(symbol, **FRI_TO_MON | change)
        except kt.KTradeLinkError as error:
            found = error
        assert not queue
        return found, sent.request.call_args

    return ask


@pytest.mark.parametrize("environment", ["paper", "live"])
def test_kiwoom_asks_for_its_general_daily_chart(environment, ask):
    (first, last), call = ask(page(MONDAY, FRIDAY), environment=environment)
    assert (first.session_date, first.volume) == ("2026-12-18", 0)
    assert (last.open, last.high, last.low, last.close) == tuple(map(Decimal, (1010, 1030, 990, 1000)))
    assert (last.volume, last.broker, last.venue, last.session, last.adjustment, last.timestamp) == (
        5_000_000_000, "kiwoom", "KRX", "extended", "adjusted", ms(12, 21))
    assert call.args == ("POST", "/api/dostk/chart")
    assert json.loads(call.kwargs["body"]) == {
        "stk_cd": "005930", "base_dt": "20261221", "upd_stkpc_tp": "1"}
    assert call.kwargs["headers"]["api-id"] == "ka10081"


def test_the_same_call_gives_the_same_bars_at_both_brokers(ask, monkeypatch):
    ours, _ = ask(page(MONDAY, FRIDAY))
    replies(monkeypatch, answer([BAR, {**BAR, "date": "20261218", "acml_vol": 0}]))
    theirs = meritz().fetch_ohlcv("005930", **FRI_TO_MON)
    fields = ("symbol", "venue", "timeframe", "timestamp", "session_date", "open", "high", "low", "close",
              "volume", "adjustment", "session", "currency")
    assert [[getattr(bar, name) for name in fields] for bar in ours] == [
        [getattr(bar, name) for name in fields] for bar in theirs]


def test_the_default_stays_the_regular_session(monkeypatch):
    sent = connection({"return_code": 0, "stk_cd": "005930", "result_list": []})
    queue = [token(), sent]
    monkeypatch.setattr("ktradelink._public_client._daily_decoder_preflight", lambda: True)
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", lambda: NOW)
    monkeypatch.setattr("http.client.HTTPSConnection", lambda *args, **options: queue.pop(0))
    query = {name: value for name, value in FRI_TO_MON.items() if name != "session"}
    with pytest.raises(kt.KTradeLinkError):
        kiwoom().fetch_ohlcv("005930", **query)
    assert sent.request.call_args.kwargs["headers"]["api-id"] == "ka11081"


@pytest.mark.parametrize("payload,options,reason,detail", [
    (page(MONDAY), {}, "daily_coverage_unproven", None),
    (page(MONDAY), {"flag": "Y", "key": "A1"}, "daily_more_pages_indicated", None),
    (page(MONDAY, FRIDAY), {"flag": "Y"}, "daily_continuation_invalid", None),
    (page(MONDAY, MONDAY, FRIDAY), {}, "daily_page_dates_invalid", None),
    (page(row("20261222"), MONDAY, FRIDAY), {}, "daily_page_dates_invalid", None),
    (page(MONDAY, row("20261220"), FRIDAY), {}, "daily_bar_on_closure", None),
    (page(MONDAY, FRIDAY), {"api_id": "ka11081"}, "quote_api_id_mismatch", None),
    (page(MONDAY, FRIDAY, stk_cd="005930_AL"), {}, "quote_symbol_unverified", None),
    ({"return_code": 0, "stk_cd": "005930", "result_list": [MONDAY]}, {}, "quote_rejected_by_decoder",
     "stk_dt_pole_chart_qry: MissingField"),
    (page(row("20261232")), {}, "quote_rejected_by_decoder", "dt: InvalidTimestamp"),
    (page(row("20261221", cur_prc="")), {}, "quote_rejected_by_decoder", "cur_prc: MissingField"),
    (page(row("20261221", low_pric="1.x")), {}, "quote_rejected_by_decoder", "low_pric: InvalidNumber"),
    (page(row("20261221", trde_qty="")), {}, "quote_rejected_by_decoder", "trde_qty: MissingField"),
])
def test_a_doubtful_kiwoom_page_is_refused(payload, options, reason, detail, ask):
    error, _ = ask(payload, **options)
    assert isinstance(error, kt.KTradeLinkError), error
    assert (error.reason, error.detail) == (reason, detail)


def test_older_rows_a_limit_and_long_ranges(ask):
    found, _ = ask(page(MONDAY, FRIDAY, row("20261217")), limit=1, flag="Y", key="A1")
    assert [bar.session_date for bar in found] == ["2026-12-18"]
    error, call = ask(page(MONDAY, FRIDAY), since=ms(12, 1, 2024))  # Only Meritz has a one-year limit.
    assert error.reason == "daily_coverage_unproven" and call is not None


@pytest.mark.parametrize("change", [
    {"path": "/api/dostk/ordr"}, {"json_body": "{}"}, {"public_headers": ()}, {"origin": "https://api.kiwoom.com"},
    {"session": "regular"}, {"venue": "NXT"}, {"venue": "BROKER_COMPOSITE"}])
def test_a_changed_plan_is_not_sent(change):
    provider, identity, _ = setup("kiwoom", "paper")
    cache = InMemoryTokenCache()
    cache.put(provider, provider.load(identity), access_token="TEST", expires_at_ms=200, now_ms=1)
    plan = plan_extended_daily("kiwoom", "005930", venue="KRX", environment="paper", since_ms=ms(12, 18),
                               until_ms=ms(12, 22), limit=None)
    assert wire.build_quote_request(plan, identity, provider, cache, now_ms=2).source == plan
    with pytest.raises(wire.TransportError):
        wire.build_quote_request(replace(plan, **change), identity, provider, cache, now_ms=2)


VENUES = {"KRX": ("", "J", None), "NXT": ("_NX", "NJ", None),
          "BROKER_COMPOSITE": ("_AL", "TJ", "KRX and NXT daily bars combined by the broker")}


@pytest.mark.parametrize("venue", VENUES)
def test_each_market_is_asked_for_and_named_the_same_way(venue, ask, monkeypatch):
    suffix, code, scope = VENUES[venue]
    ours, call = ask(page(MONDAY, FRIDAY, stk_cd="005930" + suffix), venue=venue)
    assert json.loads(call.kwargs["body"])["stk_cd"] == "005930" + suffix
    _, (sent,) = replies(monkeypatch, answer([BAR, {**BAR, "date": "20261218", "acml_vol": 0}]))
    theirs = meritz().fetch_ohlcv("005930", venue=venue, **FRI_TO_MON)
    path = sent.request.call_args.args[1]
    assert f"mrkt_div_code={code}&exch_use_yn=N&iscd=005930&" in path
    for bar in (*ours, *theirs):
        assert (bar.symbol, bar.venue, bar.scope_description, bar.currency) == ("005930", venue, scope, "KRW")
    assert [(bar.session_date, bar.close, bar.volume) for bar in ours] == [
        (bar.session_date, bar.close, bar.volume) for bar in theirs]


@pytest.mark.parametrize("asked", VENUES)
@pytest.mark.parametrize("answered", VENUES)
def test_an_answer_for_another_market_is_refused(asked, answered, ask):
    found, _ = ask(page(MONDAY, FRIDAY, stk_cd="005930" + VENUES[answered][0]), venue=asked)
    if asked == answered:
        assert len(found) == 2
    else:
        assert found.reason == "quote_symbol_unverified"


@pytest.mark.parametrize("rows,options,days", [
    ((MONDAY,), {}, ["2026-12-21"]),  # The share did not trade there on Friday.
    ((FRIDAY,), {}, ["2026-12-18"]),
    ((), {}, []),
    ((BLANK,), {}, []),
    ((BLANK,), {"flag": "Y", "key": "A1"}, "daily_more_pages_indicated"),
    ((BLANK, BLANK), {}, "quote_rejected_by_decoder"),
    ((MONDAY, BLANK), {}, "quote_rejected_by_decoder"),
    ((BLANK | {"trde_qty": "0"},), {}, "quote_rejected_by_decoder"),
    (({"dt": ""},), {}, "quote_rejected_by_decoder"),
    (({"foo": ""},), {}, "quote_rejected_by_decoder"),
    (({name: "" for name in BLANK if name != "trde_qty"},), {}, "quote_rejected_by_decoder"),
    (({},), {}, "quote_rejected_by_decoder"),
    ((MONDAY, FRIDAY), {"limit": 1}, ["2026-12-18"]),
    ((MONDAY, FRIDAY), {"flag": "Y", "key": "A1"}, ["2026-12-18", "2026-12-21"]),
    ((MONDAY, row("20261217")), {"flag": "Y", "key": "A1"}, ["2026-12-21"]),
    ((MONDAY,), {"flag": "Y", "key": "A1"}, "daily_more_pages_indicated"),
    ((), {"flag": "Y", "key": "A1"}, "daily_more_pages_indicated"),
    ((MONDAY,), {"flag": "Y"}, "daily_continuation_invalid"),
    ((MONDAY, row("20261220")), {}, "daily_bar_on_closure"),
    ((row("20261222"), MONDAY), {}, "daily_page_dates_invalid"),
    ((MONDAY, MONDAY), {}, "daily_page_dates_invalid"),
])
def test_missing_days_are_allowed_on_nxt_but_not_an_unfinished_page(rows, options, days, ask):
    found, _ = ask(page(*rows, stk_cd="005930_NX"), venue="NXT", **options)
    assert ([bar.session_date for bar in found] if type(found) is tuple else found.reason) == days


def test_missing_days_on_nxt_at_meritz(monkeypatch):
    replies(monkeypatch, answer([BAR]))
    found = meritz().fetch_ohlcv("005930", venue="NXT", **FRI_TO_MON)
    assert [bar.session_date for bar in found] == ["2026-12-21"]
    replies(monkeypatch, answer([BAR], tr_cont="1"))
    with pytest.raises(kt.IncompleteMarketData, match="daily_more_pages_indicated"):
        meritz().fetch_ohlcv("005930", venue="NXT", **FRI_TO_MON)


@pytest.mark.parametrize("flag,reason", [
    (1, "daily_continuation_invalid"), (0, "daily_continuation_invalid"), (False, "daily_continuation_invalid"),
    ("X", "daily_continuation_invalid"), (" ", "daily_continuation_invalid"), (["1"], "daily_continuation_invalid"),
    ("1", "daily_more_pages_indicated"), ("", "daily_more_pages_indicated"), (None, "daily_more_pages_indicated")])
def test_a_meritz_page_that_does_not_say_it_is_the_last_hides_no_day(flag, reason, monkeypatch):
    replies(monkeypatch, answer([BAR], tr_cont=flag))
    with pytest.raises(kt.KTradeLinkError, match=reason):
        meritz().fetch_ohlcv("005930", venue="NXT", **FRI_TO_MON)


def test_a_complete_meritz_page_needs_no_flag(monkeypatch):
    whole = answer([BAR, {**BAR, "date": "20261218"}])
    del whole["tr_cont"]
    for venue in VENUES:
        replies(monkeypatch, whole)
        assert len(meritz().fetch_ohlcv("005930", venue=venue, **FRI_TO_MON)) == 2


@pytest.mark.parametrize("start,found", [(18, False), (19, True), (20, True), (21, True)])
def test_closed_days_at_the_start_of_an_nxt_interval_need_no_bar(start, found, ask, monkeypatch):
    # 19 and 20 December are a weekend.
    query = {**FRI_TO_MON, "since": ms(12, start)}
    ours, _ = ask(page(MONDAY, stk_cd="005930_NX"), venue="NXT", since=ms(12, start), flag="Y", key="A1")
    replies(monkeypatch, answer([BAR], tr_cont="1"))
    if found:
        theirs = meritz().fetch_ohlcv("005930", venue="NXT", **query)
        assert [bar.session_date for bar in (*ours, *theirs)] == ["2026-12-21"] * 2
    else:
        assert ours.reason == "daily_more_pages_indicated"
        with pytest.raises(kt.IncompleteMarketData, match="daily_more_pages_indicated"):
            meritz().fetch_ohlcv("005930", venue="NXT", **query)


@pytest.mark.parametrize("code,error,reason", [
    ("9999\0", kt.BrokerRejected, "quote_status_not_success"), ("0000\0", kt.BrokerRejected, "quote_status_not_success"),
    ("IGW50002", kt.BrokerRejected, "quote_status_not_success")])
def test_an_empty_meritz_page_needs_a_readable_code(code, error, reason, monkeypatch):
    replies(monkeypatch, answer([], code))
    with pytest.raises(error, match=reason):
        meritz().fetch_ohlcv("005930", venue="NXT", **FRI_TO_MON)
    replies(monkeypatch, answer([]))
    assert meritz().fetch_ohlcv("005930", venue="NXT", **FRI_TO_MON) == ()
    if "\0" in code:  # Valid bars next to the damage are still read (ADR 0037).
        replies(monkeypatch, answer([BAR], code))
        assert len(meritz().fetch_ohlcv("005930", venue="NXT", **FRI_TO_MON)) == 1


def test_combined_bars_need_every_day(ask):
    for venue, suffix in (("BROKER_COMPOSITE", "_AL"), ("KRX", "")):
        for only, reason in ((MONDAY, "daily_coverage_unproven"), (BLANK, "quote_rejected_by_decoder")):
            error, _ = ask(page(only, stk_cd="005930" + suffix), venue=venue)
            assert error.reason == reason


@pytest.mark.parametrize("venue", ["NXT", "BROKER_COMPOSITE"])
def test_regular_bars_stay_krx_only(venue, monkeypatch):
    replies(monkeypatch)
    query = {name: value for name, value in FRI_TO_MON.items() if name != "session"}
    for make in (kiwoom, meritz):
        with pytest.raises(kt.UnsupportedCapability, match="venue_not_supported"):
            make().fetch_ohlcv("005930", venue=venue, **query)
        for symbol in ("005930_NX", "005930_AL"):
            with pytest.raises(kt.KTradeLinkError):
                make().fetch_ohlcv(symbol, venue=venue, **FRI_TO_MON)
    with pytest.raises(kt.InvalidVenue):
        kiwoom().fetch_ohlcv("005930", venue="SOR", **FRI_TO_MON)
