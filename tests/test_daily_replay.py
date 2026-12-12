"""Synthetic, bounded ka11081 continuation rehearsal. No transport allowed."""

import http.client
import json
from dataclasses import replace

import pytest

from ktradelink._daily_history import plan_regular_daily
from ktradelink._daily_replay import MAX_REPLAY_PAGES, OfflineDailyPage, replay_daily_pages
from ktradelink._request_plan import OfflineResponseRejected, QuotePlanUnavailable
from ktradelink.models.candle import _session_anchor

PLAN = plan_regular_daily(
    "kiwoom", "005930", environment="paper", venue="KRX", limit=None,
    since_ms=_session_anchor("2026-10-30"), until_ms=_session_anchor("2026-11-05"),
)
A, B = "SYNTHETIC_CURSOR_A", "SYNTHETIC_CURSOR_B"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("offline replay tried HTTPS")

    monkeypatch.setattr(http.client, "HTTPSConnection", blocked)


@pytest.fixture
def native():
    pytest.importorskip("_ktradelink_native")


def fixture(*dates, plan=PLAN, sent="", next_key=None):
    rows = [
        dict(dt=day, open_pric="10", high_pric="11", low_pric="9",
             cur_prc="10.0001", trde_qty="0")
        for day in dates
    ]
    return OfflineDailyPage(
        plan=plan, request_flag="Y" if sent else "N", request_key=sent,
        api_id="ka11081", status=200,
        body=json.dumps(dict(return_code=0, stk_cd="005930", result_list=rows)).encode(),
        response_flag="Y" if next_key else "N", next_key=next_key,
    )


FIRST = fixture("20261104", "20261103", next_key=A)
SECOND = fixture("20261102", "20261030", sent=A)


def reject(pages, reason, plan=PLAN):
    with pytest.raises(OfflineResponseRejected, match=reason) as caught:
        replay_daily_pages(plan, pages)
    assert caught.value.__cause__ is caught.value.__context__ is None
    for data in (A, B, "SYNTHETIC_BODY"):
        assert data not in str(caught.value) + repr(caught.value) + repr(pages)


@pytest.mark.parametrize("pages", [(), [FIRST], (FIRST,) * (MAX_REPLAY_PAGES + 1)])
def test_script_budget_checked_before_rehearsal(pages):
    reject(pages, "daily_replay_budget_invalid")


@pytest.mark.parametrize("changes", [
    {"plan": replace(PLAN)}, {"plan": replace(PLAN, environment="live")},
    {"plan": replace(PLAN, symbol="000660")}, {"plan": replace(PLAN, limit=1)},
    {"plan": replace(PLAN, until_ms=PLAN.until_ms + 1)}, {"api_id": "ka10081"},
    {"status": 429}, {"status": 200.0}, {"body": "SYNTHETIC_BODY"},
    {"body": b"x" * (1_048_576 + 1)}, {"body": b""},
])
def test_every_page_must_bind_to_the_exact_plan_and_http_success(changes):
    reject((FIRST, replace(SECOND, **changes)), "daily_replay_unbound")


def test_canonical_plan_validation_rejects_manually_changed_request():
    fake = replace(PLAN, public_headers=(("next-key", A),))
    with pytest.raises(QuotePlanUnavailable):
        replay_daily_pages(fake, (replace(FIRST, plan=fake),))


@pytest.mark.parametrize(("pages", "reason"), [
    ((replace(FIRST, request_key=B),), "request_mismatch"),
    ((FIRST, replace(SECOND, request_key=B)), "request_mismatch"),
    ((FIRST, replace(SECOND, request_flag="N")), "request_mismatch"),
    ((replace(FIRST, next_key=""), SECOND), "continuation_invalid"),
    ((replace(FIRST, response_flag="N"), SECOND), "continuation_invalid"),
    ((replace(FIRST, next_key="x\r\ny"),), "continuation_invalid"),
    ((fixture("20261104"), SECOND), "after_end"),
    ((FIRST, replace(SECOND, response_flag="Y", next_key=A)), "cursor_cycle"),
    ((FIRST, replace(SECOND, response_flag="Y", next_key=B),
      fixture("20261029", sent=B, next_key=A)), "cursor_cycle"),
])
def test_continuation_chain_cannot_be_spliced_or_repeated(pages, reason):
    reject(pages, reason)


@pytest.mark.parametrize("limit", [None, 1, 2, 3, 4, 10**80])
@pytest.mark.parametrize("reverse", [False, True])
def test_union_matches_single_page_regardless_of_page_direction(native, limit, reverse):
    plan = replace(PLAN, limit=limit)
    newer, older = ("20261104", "20261103"), ("20261102", "20261030", "20261029")
    left, right = (older, newer) if reverse else (newer, older)
    pages = (fixture(*left, plan=plan, next_key=A),
             fixture(*right, plan=plan, sent=A, next_key=B))
    bars = replay_daily_pages(plan, pages)
    assert bars == replay_daily_pages(plan, (fixture(*newer, *older, plan=plan),))
    assert [b.session_date for b in bars] == [
        "2026-10-30", "2026-11-02", "2026-11-03", "2026-11-04",
    ][:4 if limit is None else min(limit, 4)]
    assert bars[0].volume == 0 and str(bars[0].close) == "10.0001"
    assert all(cursor not in repr(bars) for cursor in (A, B))


def test_no_truncated_prefix_even_at_page_budget(native):
    pages = tuple(
        fixture(f"202609{day:02d}", sent=f"k{i}" if i else "", next_key=f"k{i + 1}")
        for i, day in enumerate((22, 21, 18, 17, 16, 15, 14, 11))
    )
    assert len(pages) == MAX_REPLAY_PAGES
    reject(pages, "daily_more_pages_indicated")
    reject((FIRST, fixture("20261030", sent=A)), "daily_coverage_unproven")
    reject((fixture(next_key=A), SECOND), "daily_replay_empty_continuation")


@pytest.mark.parametrize("body", [
    b"\xffSYNTHETIC_BODY", b'{"return_code":0,"return_code":0}',
    b'{"return_code":8005,"return_msg":"SYNTHETIC_BODY"}',
    SECOND.body.replace(b"005930", b"000660"), SECOND.body.replace(b"10.0001", b"-10.0001"),
])
def test_no_success_from_malformed_tail_even_if_first_page_satisfies_limit(native, body):
    plan = replace(PLAN, limit=1)
    pages = (fixture("20261030", plan=plan, next_key=A), replace(SECOND, plan=plan, body=body))
    reject(pages, "daily_replay_decode_failed", plan)


@pytest.mark.parametrize(("date", "reason"), [
    ("20261103", "daily_page_dates_invalid"), ("20261105", "daily_page_dates_invalid"),
    ("20261031", "daily_bar_on_closure"),
])
def test_overlap_future_or_closed_dates_fail_across_pages(native, date, reason):
    reject((FIRST, fixture("20261030", "20261102", date, sent=A)), reason)
