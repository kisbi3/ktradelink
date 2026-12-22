"""Publisher-shaped synthetic inputs only. No hardware lookup or broker traffic."""

from dataclasses import replace
from urllib.parse import parse_qsl

import pytest

from ktradelink import _https_transport as wire
from ktradelink._credential_runtime import (
    CredentialError,
    CredentialIdentity,
    CredentialPair,
    InMemoryCredentialProvider,
    InMemoryTokenCache,
)
from ktradelink._request_plan import plan_ticker_request
from ktradelink._token_codec import TokenError, TokenFailure, save_example_token_response
from tests.test_public_fetch_ticker import body, connection, serve

DEVICE = "0" * 12  # synthetic sentinel only
TOKEN = {"access_token": "TEST_MERITZ_BEARER", "token_type": "Bearer",
         "scope": "login", "expires_in": 604800}


# Meritz answers a request without them with a block page.
NAMED = (("accept", "*/*"), ("user-agent", "python-http-client/3"))


def setup_wire(broker="meritz"):
    identity = CredentialIdentity(broker, "live", "synthetic")
    provider = InMemoryCredentialProvider()
    provider.put(identity, CredentialPair("TEST+KEY", "TEST&SECRET", meritz_mac_address=DEVICE))
    return identity, provider, InMemoryTokenCache()


@pytest.mark.parametrize("device", [True, 0, "", "a" * 12, "A" * 11, "A" * 13, "Z" * 12,
                                    "1" * 11 + "\n", "０" * 12, "00:" * 4])
def test_device_input_is_an_exact_header_value(device):
    with pytest.raises(CredentialError):
        CredentialPair("TEST", "TEST", meritz_mac_address=device)


@pytest.mark.parametrize("broker", ["kis", "kiwoom", "ls", "db", "toss"])
def test_cannot_forward_program_name_to_another_broker(broker):
    ident = CredentialIdentity(broker, "live", "synthetic")
    provider = InMemoryCredentialProvider()
    provider.put(ident, CredentialPair("TEST+KEY", "TEST&SECRET", meritz_client_name="my-app"))
    with pytest.raises(wire.TransportError, match="broker_wire_contract_not_verified"):
        wire.build_token_request(ident, provider)
    with pytest.raises(CredentialError):
        CredentialPair("TEST", "TEST", meritz_client_name="my app")


@pytest.mark.parametrize("broker", ["kis", "kiwoom", "ls", "db", "toss"])
def test_cannot_forward_device_to_another_broker(broker):
    ident, provider, _ = setup_wire(broker)
    with pytest.raises(wire.TransportError, match="broker_wire_contract_not_verified"):
        wire.build_token_request(ident, provider)


@pytest.mark.parametrize("expires", [604800, "604800", 3600, "3600"])
def test_meritz_token_and_quote_are_separately_bound(monkeypatch, expires):
    ident, provider, cache = setup_wire()
    request = wire.build_token_request(ident, provider)
    assert (request.method, request.origin, request.path, request.query) == (
        "POST", "https://openapi.imeritz.com:9443", "/oauth2/token", (),
    )
    assert request.headers == (("content-type", "application/x-www-form-urlencoded"), *NAMED)
    assert parse_qsl(request.body.decode()) == [
        ("grant_type", "client_credentials"), ("client_id", "TEST+KEY"),
        ("client_secret", "TEST&SECRET"), ("scope", "login"),
    ]
    serve(monkeypatch, connection(data=body(dict(TOKEN, expires_in=expires))))
    monkeypatch.setattr(wire, "_wall_clock_ms", lambda: 1000)
    response = wire.HttpsTransport(network_enabled=True).send(request)
    lease = save_example_token_response(response, ident, provider, cache, now_ms=1500)
    assert lease.expires_at_ms == 1000 + int(expires) * 1000
    plan = plan_ticker_request("meritz", "005930", venue="KRX", environment="live")
    quote = wire.build_quote_request(plan, ident, provider, cache, now_ms=1501)
    assert (quote.method, quote.origin, quote.path, quote.query, quote.body) == (
        "GET", request.origin, "/market/v1/prices",
        (("mrkt_div_code", "J"), ("iscd", "005930")), None,
    )
    assert quote.headers == (("authorization", "Bearer TEST_MERITZ_BEARER"),
                             ("mac_address", DEVICE), *NAMED)
    for secret in ("TEST+KEY", "TEST&SECRET", TOKEN["access_token"], DEVICE):
        assert secret not in repr((request, response, lease, quote, provider.load(ident).pair))
    for headers in [quote.headers[:1], quote.headers + (("host", "unknown"),), quote.headers[:2],
                    (quote.headers[0], ("mac_address", "F" * 12), *NAMED)]:
        with pytest.raises(wire.TransportError):
            replace(quote, headers=headers)


@pytest.mark.parametrize("change", [
    {"token_type": "Basic"}, {"token_type": None}, {"access_token": "A" * 8193}, {"error": None},
    {"access_token": "T\nEST"}, {"access_token": ""}, {"access_token": None},
    *({"expires_in": ttl} for ttl in (None, True, 1.0, 0, -1, "001", "1 ", "０", 604801)),
])
def test_reject_untrusted_meritz_token_shapes(monkeypatch, change):
    ident, provider, cache = setup_wire()
    request = wire.build_token_request(ident, provider)
    serve(monkeypatch, connection(data=body(TOKEN | change)))
    response = wire.HttpsTransport(network_enabled=True).send(request)
    with pytest.raises(TokenError) as error:
        save_example_token_response(response, ident, provider, cache, now_ms=1500)
    assert error.value.kind is TokenFailure.INVALID_RESPONSE
    with pytest.raises(CredentialError):
        cache.get(provider, ident, now_ms=1501)


@pytest.mark.parametrize("change,drop", [
    ({}, "scope"), ({}, "token_type"), ({"scope": "oob"}, None), ({"token_type": "bearer"}, None),
    ({"rsp_cd": "0000", "rsp_msg": "", "extra": [1]}, "scope"), ({"rsp_cd": None}, None),
    ({"rsp_cd": ""}, None), *(({"code": code}, None) for code in (None, 0, 200, "0", "200", "0000")),
    ({"access_token": "A" * 1500}, None),
])
def test_only_the_token_and_its_lifetime_are_needed(monkeypatch, change, drop):
    ident, provider, cache = setup_wire()
    answer = {key: value for key, value in (TOKEN | change).items() if key != drop}
    serve(monkeypatch, connection(data=body(answer)))
    monkeypatch.setattr(wire, "_wall_clock_ms", lambda: 1000)
    request = wire.build_token_request(ident, provider)
    response = wire.HttpsTransport(network_enabled=True).send(request)
    lease = save_example_token_response(response, ident, provider, cache, now_ms=1500)
    assert (lease.access_token, lease.expires_at_ms) == (answer["access_token"], 604_801_000)
