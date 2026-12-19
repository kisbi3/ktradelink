"""Synthetic listing identity checks, including unknown venue and metadata."""

from dataclasses import FrozenInstanceError, replace
from typing import get_type_hints

import pytest

import ktradelink as kt
from ktradelink.catalog import Listing, MarketCatalog
from ktradelink.models import Market

ROW = Market("toss", "KOSDAQ", "0101N0", "가상", "ETF", False, "KR0000000000")
SCOPE = dict(broker="toss", environment="live", market="KOSDAQ")


def test_board_does_not_imply_venue():
    catalog = MarketCatalog.from_markets(iter([ROW]), environment="live")
    found = catalog.lookup("0101N0", **SCOPE)
    assert found.details is ROW and found.venue is None
    assert catalog.find("0101N0") == (found,)
    assert catalog.find("005930") == ()
    for venue in ("KRX", "NXT", "BROKER_COMPOSITE"):
        assert catalog.lookup("0101N0", venue=venue, **SCOPE) is None
    assert get_type_hints(MarketCatalog.lookup)["return"] == Listing | None
    with pytest.raises(FrozenInstanceError):
        found.venue = "KRX"


def test_no_cross_source_join_or_implicit_choice():
    base = Listing(**SCOPE, symbol=ROW.symbol, details=ROW)
    rows = [base, replace(base, environment="paper"), replace(base, market="KOSPI", details=None)]
    rows.extend(replace(base, venue=v) for v in ("KRX", "NXT", "BROKER_COMPOSITE"))
    rows.extend(replace(base, broker=b, details=None) for b in ("kis", "kiwoom", "ls", "db", "meritz"))
    index = MarketCatalog(rows)
    assert len(index) == len(rows)
    assert index.find(ROW.symbol) == tuple(rows)
    for listing in rows:
        assert index.lookup(listing.symbol, broker=listing.broker, environment=listing.environment,
                            market=listing.market, venue=listing.venue) is listing
    assert index.lookup(ROW.symbol, broker="kis", environment="paper", market="KOSDAQ") is None


@pytest.mark.parametrize("bad", ["A005930", "005930_NX", "0101n0", "０１０１Ｎ０", "00593 ", None])
def test_no_symbol_rewrites(bad):
    with pytest.raises(kt.InvalidSymbol):
        Listing(**SCOPE, symbol=bad)
    with pytest.raises(kt.InvalidSymbol):
        MarketCatalog([]).find(bad)


def test_conflicts_and_bad_input_rejected():
    base = Listing(**SCOPE, symbol=ROW.symbol, details=ROW)
    with pytest.raises(kt.InvalidParameter, match="duplicate_listing"):
        MarketCatalog.from_markets([ROW, replace(ROW, name="다른 이름")], environment="live")
    with pytest.raises(kt.InvalidParameter, match="listing_identity_mismatch"):
        replace(base, broker="ls")
    with pytest.raises(kt.InvalidParameter):
        MarketCatalog.from_markets([], environment="demo")
    with pytest.raises(kt.InvalidParameter):
        MarketCatalog.from_markets([None], environment="live")
    for change in (dict(broker="unknown"), dict(market="KRX"), dict(environment="PAPER")):
        with pytest.raises(kt.InvalidParameter):
            replace(base, **change)
    with pytest.raises(kt.InvalidVenue):
        replace(base, venue="KOSDAQ")
