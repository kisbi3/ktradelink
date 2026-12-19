"""Publisher-example tokens are synthetic; no token is ever issued over the network."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from ktradelink._credential_runtime import (
    CredentialError,
    CredentialIdentity,
    CredentialPair,
    InMemoryCredentialProvider,
    InMemoryTokenCache,
)
from ktradelink._https_transport import WireResponse, build_token_request
from ktradelink._token_codec import TokenError, TokenFailure, save_example_token_response

KST = timezone(timedelta(hours=9))


def setup(broker):
    identity=CredentialIdentity(broker,'live','example')
    provider=InMemoryCredentialProvider()
    provider.put(identity,CredentialPair('NOT_REAL_APP_KEY','NOT_REAL_SECRET'))
    request=build_token_request(identity,provider)
    return identity,provider,request


@pytest.mark.parametrize('broker,fields',[
    ('kis', {'access_token':'SYNTHETIC_KIS','access_token_token_expired':'2027-01-02 12:01:03'}),
    ('kiwoom',{'token':'SYNTHETIC_KIWOOM','expires_dt':'20270102120103','return_code':0}),
])
def test_token_example_parses_exact_publisher_expiry_and_scoped_cache(
        broker, fields, receive_token_response):
    identity,provider,req=setup(broker)
    cache=InMemoryTokenCache()
    fields = {**fields, 'token_type': 'Bearer'}
    response=receive_token_response(req,json.dumps(fields).encode('utf-8'))
    issued=save_example_token_response(
        response,identity,provider,cache,now_ms=0,
        kis_expiry_timezone=KST if broker == 'kis' else None,
    )
    expected=int(datetime(2027,1,2,12,1,3,tzinfo=KST).timestamp()*1000)
    assert issued.expires_at_ms==expected
    assert cache.get(provider,identity,now_ms=expected-1) is issued
    with pytest.raises(CredentialError):
        cache.get(provider,identity,now_ms=expected)
    assert 'SYNTHETIC_KIS' not in repr(issued) and 'SYNTHETIC_KIWOOM' not in repr(issued)


@pytest.mark.parametrize('broker,fields',[
 ('kis',{}),('kis',{'access_token':'X','access_token_token_expired':'not time'}),
 ('kis',{'access_token':'X','access_token_token_expired':'2027-01-02 12:01:03','token_type':'MAC'}),
 ('kiwoom',{'token':'X','expires_dt':'invalid'}),
 ('kiwoom',{'token':'X','expires_dt':'20270102120103','return_code':1}),
 ('kiwoom',{'token':'X','expires_dt':'20270102120103','return_code':True}),
])
def test_invalid_response_never_cache_or_expose_body(broker,fields):
    identity,p,req=setup(broker)
    cache=InMemoryTokenCache()
    response=WireResponse(req,200,json.dumps(fields).encode('utf-8'))
    with pytest.raises(TokenError) as error:
        save_example_token_response(response,identity,p,cache,now_ms=0)
    assert error.value.kind is TokenFailure.INVALID_RESPONSE
    assert error.value.__context__ is None
    assert 'SYNTHETIC' not in str(error.value)
    with pytest.raises(CredentialError):
        cache.get(p,identity,now_ms=0)


def test_stale_credentials_cannot_bind_token_returned_after_rotation():
    identity,p,req=setup('kiwoom')
    p.put(identity,CredentialPair('ROTATED_KEY','ROTATED_SECRET'))
    response=WireResponse(req,200,b'{"token":"X","expires_dt":"20270102120103"}')
    with pytest.raises(TokenError) as error:
        save_example_token_response(response,identity,p,InMemoryTokenCache(),now_ms=0)
    assert error.value.kind is TokenFailure.STALE_CREDENTIAL


def test_malformed_utf8_and_non_dict_response_are_static():
    identity,p,req=setup('kis')
    for data in (b'\xff', b'[]', b'SYNTHETIC_BAD_PAYLOAD', b'{}'):
        with pytest.raises(TokenError) as error:
            save_example_token_response(WireResponse(req,200,data),identity,p,
                                        InMemoryTokenCache(),now_ms=0)
        assert error.value.kind is TokenFailure.INVALID_RESPONSE
        assert error.value.__context__ is None


def test_status_must_be_exactly_200_and_no_guess_on_missing_fields():
    identity,p,req=setup('kis')
    for status in (201,204,206,302,401,429):
        with pytest.raises(TokenError):
            save_example_token_response(WireResponse(req,status,b'{}'),identity,p,
                                        InMemoryTokenCache(),now_ms=0)


@pytest.mark.parametrize("body", [
    b'{"access_token":"A","access_token":"B","access_token_token_expired":"2027-01-02 12:01:03"}',
    b'{"access_token":"A","access_token_token_expired":"2027-01-02 12:01:03","meta":{"a":0,"a":1}}',
    b'{"access_token":"A","access_token_token_expired":"2027-01-02 12:01:03","extra":NaN}',
    b'{' + b' ' * (1_048_576 + 1) + b'}',
])
def test_duplicate_nonfinite_and_oversize_token_json_are_rejected(body):
    identity, provider, request = setup("kis")
    with pytest.raises(TokenError) as caught:
        save_example_token_response(WireResponse(request, 200, body), identity, provider,
                                    InMemoryTokenCache(), now_ms=0)
    assert caught.value.kind is TokenFailure.INVALID_RESPONSE
    assert caught.value.__context__ is None


@pytest.mark.parametrize("seconds,expected_ms", [(60, 62_000), (120, 122_000), (86_400, 122_000)])
def test_kis_relative_lifetime_can_only_shorten_the_explicit_absolute_expiry(
        receive_token_response, seconds, expected_ms):
    identity, provider, request = setup("kis")
    cache = InMemoryTokenCache()
    payload = {
        "access_token": "SYNTHETIC", "token_type": "Bearer", "expires_in": seconds,
        "access_token_token_expired": "1970-01-01 09:02:02",
    }
    response = receive_token_response(request, json.dumps(payload).encode(), clock=(1000, 2000))
    lease = save_example_token_response(
        response, identity, provider, cache, now_ms=5000, kis_expiry_timezone=KST,
    )
    assert lease.expires_at_ms == expected_ms
    assert cache.get(provider, identity, now_ms=expected_ms - 1) is lease
    with pytest.raises(CredentialError):
        cache.get(provider, identity, now_ms=expected_ms)


@pytest.mark.parametrize("seconds", [None, 0, -1, True, 1.0, "86400", 86_401, [], {}])
def test_malformed_kis_relative_cap_is_rejected_without_caching(receive_token_response, seconds):
    identity, provider, request = setup("kis")
    cache = InMemoryTokenCache()
    payload = {
        "access_token": "SYNTHETIC", "token_type": "Bearer", "expires_in": seconds,
        "access_token_token_expired": "2027-01-02 09:02:02",
    }
    response = receive_token_response(request, json.dumps(payload).encode())
    with pytest.raises(TokenError) as caught:
        save_example_token_response(
            response, identity, provider, cache, now_ms=1000, kis_expiry_timezone=KST,
        )
    assert caught.value.kind is TokenFailure.INVALID_RESPONSE
    assert caught.value.__context__ is None and "SYNTHETIC" not in str(caught.value)
    with pytest.raises(CredentialError):
        cache.get(provider, identity, now_ms=1000)


@pytest.mark.parametrize("case", ["no_zone", "no_date", "expired_date", "expired_cap"])
def test_kis_seconds_never_replace_expiry_or_caller_timezone(receive_token_response, case):
    identity, provider, request = setup("kis")
    payload = {
        "access_token": "SYNTHETIC", "token_type": "Bearer", "expires_in": 1,
        "access_token_token_expired": "1970-01-01 09:00:30",
    }
    if case == "no_date":
        del payload["access_token_token_expired"]
    elif case == "expired_date":
        payload["access_token_token_expired"] = "1970-01-01 09:00:01"
    response = receive_token_response(request, json.dumps(payload).encode())
    with pytest.raises(TokenError) as caught:
        save_example_token_response(
            response, identity, provider, InMemoryTokenCache(),
            now_ms=2000 if case == "expired_cap" else 1000,
            kis_expiry_timezone=None if case == "no_zone" else KST,
        )
    assert caught.value.kind is (
        TokenFailure.EVIDENCE_MISSING if case == "no_zone" else TokenFailure.INVALID_RESPONSE
    )
