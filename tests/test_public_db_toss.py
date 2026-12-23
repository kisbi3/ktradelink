"""Offline tests for DB and Toss public fetch_ticker (ADR 0018).

No socket, DNS, broker, account or order call is ever made. All credentials,
tokens and response payloads are synthetic.
"""

from decimal import Decimal

import pytest

import ktradelink
from ktradelink import _public_client
from ktradelink.errors import (
    AuthenticationError,
    BrokerRejected,
    DeliveryState,
    InvalidParameter,
    NetworkDisabled,
    ResponseSchemaError,
    UnsupportedCapability,
)
from ktradelink.models import Ticker
from tests.test_public_fetch_ticker import (
    KEY,
    NOW_MS,
    SECRET,
    SECRETS,
    UPSTREAM,
    Clock,
    body,
    connection,
    serve,
)

DB_TOKEN = {"access_token": "SYNTHETIC_DB_BEARER", "scope": "oob",
            "token_type": "Bearer", "expires_in": 86400}
DB_QUOTE = {"rsp_cd": "00000", "Out": {"Prpr": "55550", "Oprc": "54300",
                                       "Hprc": "55900", "Lprc": "54200"}}
TOSS_TOKEN = {"access_token": "SYNTHETIC_TOSS_BEARER", "token_type": "Bearer",
              "expires_in": 86400}
TOSS_QUOTE = {"result": [{"symbol": "005930", "timestamp": "2026-03-25T09:30:00.123+09:00",
                          "lastPrice": "72000", "currency": "KRW"}]}


def _db_client(*, allow_network: bool = True, accept_unverified: bool = True,
               prod_ack: bool = True, no_prior_ack: bool = True,
               environment: str = "live") -> ktradelink.BrokerClient:
    return ktradelink.connect(
        "db",
        environment=environment,
        credentials=ktradelink.Credentials(KEY, SECRET),
        allow_network=allow_network,
        accept_unverified=accept_unverified,
        db_production_key_acknowledged=prod_ack,
        db_no_prior_token_acknowledged=no_prior_ack,
    )


def _toss_client(*, allow_network: bool = True, accept_unverified: bool = True,
                 environment: str = "live") -> ktradelink.BrokerClient:
    return ktradelink.connect(
        "toss",
        environment=environment,
        credentials=ktradelink.Credentials(KEY, SECRET),
        allow_network=allow_network,
        accept_unverified=accept_unverified,
    )


# --- capabilities & connect validation -------------------------------------

def test_db_and_toss_live_capabilities_are_documented_candidate():
    for broker in ("db", "toss"):
        caps = {c.environment: c for c in ktradelink.capabilities(broker)
                if c.method == "fetch_ticker"}
        assert caps["live"].state == "documented_candidate"
        assert caps["paper"].state == "unsupported"
    meritz = {c.environment: c for c in ktradelink.capabilities("meritz") if c.method == "load_markets"}
    assert meritz["live"].state == "unsupported"
    assert meritz["paper"].state == "unsupported"


def test_db_connect_requires_both_acknowledgements_when_network_enabled():
    with pytest.raises(UnsupportedCapability) as missing_both:
        _db_client(prod_ack=False, no_prior_ack=False)
    assert missing_both.value.reason == "db_acknowledgements_required"

    with pytest.raises(UnsupportedCapability) as missing_prod:
        _db_client(prod_ack=False, no_prior_ack=True)
    assert missing_prod.value.reason == "db_acknowledgements_required"

    with pytest.raises(UnsupportedCapability) as missing_prior:
        _db_client(prod_ack=True, no_prior_ack=False)
    assert missing_prior.value.reason == "db_acknowledgements_required"


def test_db_connect_allows_offline_without_acknowledgements():
    client = _db_client(allow_network=False, accept_unverified=False,
                        prod_ack=False, no_prior_ack=False)
    with pytest.raises(NetworkDisabled):
        client.fetch_ticker("005930")


@pytest.mark.parametrize("broker", ["kis", "kiwoom", "ls", "toss"])
def test_db_acknowledgements_rejected_for_other_brokers(broker):
    with pytest.raises(InvalidParameter) as err:
        ktradelink.connect(
            broker,
            environment="live",
            credentials=ktradelink.Credentials(KEY, SECRET),
            db_production_key_acknowledged=True,
        )
    assert err.value.reason == "db_acknowledgements_only_for_db"


@pytest.mark.parametrize("bad_flag", [1, "true", None])
def test_db_acknowledgements_must_be_exact_bool(bad_flag):
    with pytest.raises(InvalidParameter) as err:
        ktradelink.connect(
            "db",
            environment="live",
            credentials=ktradelink.Credentials(KEY, SECRET),
            db_production_key_acknowledged=bad_flag,
        )
    assert err.value.reason == "flags_must_be_bool"


def test_db_and_toss_paper_environments_stay_unsupported():
    with pytest.raises(UnsupportedCapability):
        _db_client(environment="paper")
    with pytest.raises(UnsupportedCapability):
        _toss_client(environment="paper")


# --- DB negative preflight (PR #35 L1) -------------------------------------

def test_db_preflight_rejects_old_native_build_that_accepts_missing_rsp_cd(monkeypatch):
    def stale_decoder(broker, symbol, venue, payload):
        # Simulates an old v2 native wheel that decoded DB without rsp_cd.
        return Ticker(symbol=symbol, venue=venue, broker=broker, last=Decimal("72000"))

    monkeypatch.setattr("ktradelink._native.decode_ticker_candidate", stale_decoder)
    assert _public_client._decoder_preflight("db") is False


def test_db_preflight_passes_when_missing_rsp_cd_is_rejected(monkeypatch):
    def strict_decoder(broker, symbol, venue, payload):
        if '"rsp_cd":"00000"' not in payload:
            raise ValueError("rsp_cd: MissingRequired")
        return Ticker(symbol=symbol, venue=venue, broker=broker, last=Decimal("72000"))

    monkeypatch.setattr("ktradelink._native.decode_ticker_candidate", strict_decoder)
    assert _public_client._decoder_preflight("db") is True


# --- Toss envelope & DB quote status checks --------------------------------

@pytest.mark.parametrize("payload,expected_cls,expected_reason", [
    ({"error": {"code": "stock-not-found", "message": UPSTREAM}},
     BrokerRejected, "quote_status_not_success"),
    ({"result": TOSS_QUOTE["result"], "error": {"code": "x"}},
     ResponseSchemaError, "quote_ambiguous_result_and_error"),
    ({}, ResponseSchemaError, "quote_status_missing"),
    ({"result": "not-a-list"}, ResponseSchemaError, "quote_status_invalid"),
])
def test_toss_quote_envelope_checks(payload, expected_cls, expected_reason, monkeypatch):
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", Clock(NOW_MS))
    monkeypatch.setattr(_public_client, "_decoder_preflight", lambda _b: True)
    serve(monkeypatch, connection(data=body(TOSS_TOKEN)), connection(data=body(payload)))
    client = _toss_client()
    with pytest.raises(expected_cls) as caught:
        client.fetch_ticker("005930")
    assert caught.value.reason == expected_reason
    assert caught.value.stage == "quote"
    assert caught.value.delivery is DeliveryState.RESPONSE_RECEIVED
    for secret in SECRETS:
        assert secret not in str(caught.value)


def test_db_and_toss_fetch_ticker_happy_path_with_mocked_decoder(monkeypatch):
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", Clock(NOW_MS))
    monkeypatch.setattr(_public_client, "_decoder_preflight", lambda _b: True)

    def fake_decode(plan, *, http_status, json_text):
        return Ticker(symbol=plan.symbol, venue=plan.venue, broker=plan.broker,
                      last=Decimal("55550"))

    monkeypatch.setattr(_public_client, "decode_offline_quote_response", fake_decode)

    # DB alphanumeric symbol (ADR 0016)
    db_tok = {**DB_TOKEN, "access_token": "SYNTHETIC_DB_UNIQUE_HAPPY"}
    serve(monkeypatch, connection(data=body(db_tok)), connection(data=body(DB_QUOTE)))
    db_ticker = _db_client().fetch_ticker("0000D0")
    assert db_ticker.broker == "db"
    assert db_ticker.symbol == "0000D0"
    assert db_ticker.volume is None

    # Toss alphanumeric symbol (ADR 0016)
    toss_quote_alpha = {"result": [{"symbol": "0101N0", "lastPrice": "55550", "currency": "KRW"}]}
    serve(monkeypatch, connection(data=body(TOSS_TOKEN)), connection(data=body(toss_quote_alpha)))
    toss_ticker = _toss_client().fetch_ticker("0101N0")
    assert toss_ticker.broker == "toss"
    assert toss_ticker.symbol == "0101N0"
    assert toss_ticker.volume is None


def test_toss_401_drops_cached_token_without_retrying(monkeypatch):
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", Clock(NOW_MS))
    monkeypatch.setattr(_public_client, "_decoder_preflight", lambda _b: True)
    factory = serve(
        monkeypatch,
        connection(data=body(TOSS_TOKEN)),
        connection(status=401, data=b"{}"),
        connection(data=body({**TOSS_TOKEN, "access_token": "SYNTHETIC_TOSS_BEARER_2"})),
        connection(status=401, data=b"{}"),
    )
    client = _toss_client()
    with pytest.raises(AuthenticationError) as first:
        client.fetch_ticker("005930")
    assert first.value.stage == "quote"
    assert first.value.delivery is DeliveryState.RESPONSE_RECEIVED
    assert factory.call_count == 2  # zero retry

    with pytest.raises(AuthenticationError):
        client.fetch_ticker("005930")
    assert factory.call_count == 4  # dropped token triggered fresh token on 2nd call


def test_db_reissued_token_fails_closed_even_when_acknowledged(monkeypatch):
    monkeypatch.setattr("ktradelink._https_transport._wall_clock_ms", Clock(NOW_MS))
    monkeypatch.setattr(_public_client, "_decoder_preflight", lambda _b: True)
    reused = {**DB_TOKEN, "access_token": "SYNTHETIC_DB_REISSUED_TOKEN"}
    # Client 1 receives token once; client 2 receives the same token digest on a later send.
    serve(
        monkeypatch,
        connection(data=body(reused)),
        connection(data=body({"rsp_cd": "99999"})),
        connection(data=body(reused)),
    )
    with pytest.raises(BrokerRejected):
        _db_client().fetch_ticker("005930")

    with pytest.raises(ResponseSchemaError) as caught:
        _db_client().fetch_ticker("005930")
    assert caught.value.reason == "token_reissued_with_unverifiable_expiry"
    assert caught.value.stage == "token"
    assert caught.value.delivery is DeliveryState.RESPONSE_RECEIVED
