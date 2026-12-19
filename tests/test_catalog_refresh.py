"""Synthetic manifests only. A board does not supply a quote venue."""

from dataclasses import replace

import pytest

from ktradelink._catalog_refresh import CatalogSlot
from ktradelink.catalog import Listing
from ktradelink.errors import InvalidParameter
from ktradelink.models import Market


@pytest.fixture(params=["kis", "kiwoom"])
def initial(request):
    slot = CatalogSlot(request.param, "paper", "KOSPI")
    row = Listing(request.param, "paper", "KOSPI", "005930")
    old = slot.publish(slot.begin(), (row,), complete=True, expected_rows=1, now_ms=0, expires_ms=10)
    return slot, row, old


@pytest.mark.parametrize("change", [
    {"complete": False}, {"complete": 1}, {"expected_rows": 3}, {"expected_rows": True},
    {"expires_ms": 5}, {"expires_ms": False}, {"now_ms": -1},
])
def test_incomplete_or_expired_replacement_preserves_unexpired_snapshot(initial, change):
    slot, row, old = initial
    options = dict(complete=True, expected_rows=2, now_ms=5, expires_ms=20)
    with pytest.raises(InvalidParameter):
        slot.publish(slot.begin(), (row, replace(row, symbol="000660")), **(options | change))
    assert slot.read(now_ms=9) is old
    assert slot.read(now_ms=10) is None
    with pytest.raises(InvalidParameter, match="clock"):
        slot.read(now_ms=9)


@pytest.mark.parametrize("change", [
    {}, {"broker": "ls"}, {"market": "KOSDAQ"}, {"environment": "live"}, {"venue": "KRX"},
])
def test_duplicate_or_mixed_last_row_rejects_whole_refresh(initial, change):
    slot, row, old = initial
    with pytest.raises(InvalidParameter):
        slot.publish(slot.begin(), (row, replace(row, **change)), complete=True, expected_rows=2,
                     now_ms=1, expires_ms=12)
    assert slot.read(now_ms=2) is old


def test_empty_or_replayed_attempt_cannot_replace_or_resurrect(initial):
    slot, row, old = initial
    options = dict(complete=True, expected_rows=1, now_ms=3, expires_ms=50)
    failed = slot.begin()
    with pytest.raises(InvalidParameter, match="incomplete"):
        slot.publish(failed, (), **(options | {"expected_rows": 0}))
    with pytest.raises(InvalidParameter, match="stale"):
        slot.publish(failed, (row,), **options)
    assert slot.read(now_ms=3) is old
    late = slot.begin()
    replacement = replace(row, symbol="000660")
    fresh = slot.publish(slot.begin(), (replacement,), **options)
    with pytest.raises(InvalidParameter, match="stale"):
        slot.publish(late, (row,), **options)
    assert slot.read(now_ms=10) is fresh
    assert fresh.find(row.symbol) == () and fresh.find(replacement.symbol) == (replacement,)
    late = slot.begin()
    slot.invalidate()
    with pytest.raises(InvalidParameter, match="stale"):
        slot.publish(late, (row,), **options)
    assert slot.read(now_ms=11) is None


def test_restored_details_are_revalidated_and_detached(initial):
    slot, row, _ = initial
    details = Market(row.broker, row.market, row.symbol, "가상", "ETF", False, "KR0000000000")
    enriched = replace(row, details=details)
    options = dict(complete=True, expected_rows=1, now_ms=2, expires_ms=12)
    snapshot = slot.publish(slot.begin(), (enriched,), **options)
    object.__setattr__(details, "name", "")
    with pytest.raises(InvalidParameter, match="invalid_listing"):
        slot.publish(slot.begin(), (enriched,), **options)
    assert slot.read(now_ms=3) is snapshot
    assert snapshot.find(row.symbol)[0].details.name == "가상"
