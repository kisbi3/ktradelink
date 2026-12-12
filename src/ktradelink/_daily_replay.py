"""Private, bounded ka11081 replay of synthetic pages. No I/O or tokens.

The entire script is provided in memory. Fixture request keys are checked
against earlier fixture responses and can never populate a wire plan.
"""

from dataclasses import dataclass
from heapq import merge
from operator import attrgetter

from ktradelink._daily_history import (
    API_ID,
    DailyContinuation,
    RegularDailyPlan,
    continuation_hint,
    plan_regular_daily,
    select_daily,
)
from ktradelink._native import decode_kiwoom_regular_daily_candidate
from ktradelink._request_plan import OfflineResponseRejected, QuotePlanUnavailable
from ktradelink.errors import IncompleteMarketData, ResponseSchemaError
from ktradelink.models import Candle

# Local rehearsal bounds. These do not describe a publisher's page size or quota.
MAX_REPLAY_PAGES = 8
_MAX_PAGE_BYTES = 1_048_576


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class OfflineDailyPage:
    """One synthetic request/response pair, pinned to the same plan object."""

    plan: RegularDailyPlan
    request_flag: str
    request_key: str
    status: int
    api_id: str
    body: bytes
    response_flag: str | None = None
    next_key: str | None = None


def _check_script(
    plan: RegularDailyPlan, pages: tuple[OfflineDailyPage, ...],
) -> DailyContinuation:
    if type(plan) is not RegularDailyPlan or plan != plan_regular_daily(
        plan.broker, plan.symbol, venue=plan.venue, environment=plan.environment,
        since_ms=plan.since_ms, until_ms=plan.until_ms, limit=plan.limit,
    ):
        raise QuotePlanUnavailable("Invalid regular daily plan")
    if type(pages) is not tuple or not 1 <= len(pages) <= MAX_REPLAY_PAGES:
        raise OfflineResponseRejected("daily_replay_budget_invalid")

    seen: set[str] = set()
    expected_key = ""
    hint = DailyContinuation.NONE
    for index, page in enumerate(pages):
        if (type(page) is not OfflineDailyPage or page.plan is not plan
                or type(page.status) is not int or page.status != 200
                or type(page.api_id) is not str or page.api_id != API_ID
                or type(page.body) is not bytes or not 0 < len(page.body) <= _MAX_PAGE_BYTES):
            raise OfflineResponseRejected("daily_replay_unbound")
        if (type(page.request_flag) is not str or type(page.request_key) is not str
                or page.request_flag != ("Y" if index else "N")
                or page.request_key != expected_key):
            raise OfflineResponseRejected("daily_replay_request_mismatch")
        hint = continuation_hint(page.response_flag, page.next_key)
        if hint is DailyContinuation.INVALID:
            raise OfflineResponseRejected("daily_continuation_invalid")
        if hint is DailyContinuation.MORE:
            assert isinstance(page.next_key, str)
            if page.next_key in seen:
                raise OfflineResponseRejected("daily_replay_cursor_cycle")
            expected_key = page.next_key
            seen.add(expected_key)
        elif index + 1 < len(pages):
            raise OfflineResponseRejected("daily_replay_after_end")
    return hint


def _decode(page: OfflineDailyPage) -> tuple[Candle, ...]:
    try:
        return decode_kiwoom_regular_daily_candidate(
            page.plan.symbol, page.plan.venue, "adjusted", page.body.decode("utf-8"),
        )
    except (ValueError, TypeError, RuntimeError, OverflowError):
        pass
    # Discard decoding exceptions, which can retain input bytes.
    raise OfflineResponseRejected("daily_replay_decode_failed")


def replay_daily_pages(
    plan: RegularDailyPlan, pages: tuple[OfflineDailyPage, ...],
) -> tuple[Candle, ...]:
    """Validate all pages, then check the requested prefix across the union.

    Page direction is deliberately unspecified. Every native page is sorted
    ascending. A duplicate date anywhere, even with identical prices, fails.
    """
    hint = _check_script(plan, pages)
    decoded = []
    for page in pages:
        bars = _decode(page)
        if not bars and page.response_flag == "Y":
            raise OfflineResponseRejected("daily_replay_empty_continuation")
        decoded.append(bars)
    combined = tuple(merge(*decoded, key=attrgetter("timestamp")))
    try:
        return select_daily(plan, combined, continuation=hint)
    except (IncompleteMarketData, ResponseSchemaError) as error:
        reason = error.reason
    # A rehearsal never reports the public transport's delivery state.
    raise OfflineResponseRejected(reason)
