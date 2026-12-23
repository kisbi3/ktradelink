"""Recheck every selection without evaluating unrelated methods or reusing stale grants."""

from unittest.mock import Mock

import pytest

import ktradelink as kt
from ktradelink import _paper, _public_client, _request_plan, engine


@pytest.mark.parametrize("broker", _public_client.KNOWN_BROKERS)
def test_selection_preserves_all_capability_rows(broker):
    rows = kt.capabilities(broker)
    assert len(rows) == 28
    for row in rows:
        if row.state == "documented_candidate":
            engine._check_route(broker, row.environment, row.method)
        else:
            with pytest.raises(kt.UnsupportedCapability):
                engine._check_route(broker, row.environment, row.method)


@pytest.mark.parametrize("environment", ["paper", "live"])
def test_one_row_per_lookup_and_no_stale_authorization(environment, monkeypatch):
    module = _paper if environment == "paper" else engine
    probe = Mock(wraps=_public_client._capability)
    monkeypatch.setattr(module, "_capability", probe)
    engine._check_route("kiwoom", environment, "fetch_ticker")
    probe.assert_called_once_with("kiwoom", environment, "fetch_ticker")
    monkeypatch.delitem(_public_client._FETCH_TICKER, "kiwoom")
    with pytest.raises(kt.UnsupportedCapability):
        engine._check_route("kiwoom", environment, "fetch_ticker")
    assert probe.call_count == 2


def test_no_cached_paper_origin_after_successful_registration(monkeypatch):
    with engine.BrokerEngine(environment="paper") as scope:
        scope.add_broker("kiwoom", credentials=kt.Credentials("SYNTHETIC", "SYNTHETIC"))
        assert scope._client("kiwoom", "fetch_ticker").environment == "paper"
        monkeypatch.setitem(_request_plan._PAPER_ORIGINS, "kiwoom",
                            _request_plan._LIVE_ORIGINS["kiwoom"])
        with pytest.raises(kt.UnsupportedCapability, match="broker_paper_route_unsupported"):
            scope.fetch_ticker("kiwoom", "005930")
