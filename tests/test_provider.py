import asyncio
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.provider import (
    LinkedInProvider,
    MockProvider,
    ProviderExpired,
    ProviderRejected,
    ProviderUnknown,
)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def provider():
    return LinkedInProvider("client-id", "client-secret", "https://example.test/callback")


def test_authorization_contains_state_and_required_scopes(provider):
    query = parse_qs(urlparse(run(provider.authorization_url("nonce"))).query)
    assert query["state"] == ["nonce"]
    assert set(query["scope"][0].split()) == {"openid", "profile", "w_member_social"}
    assert query["response_type"] == ["code"]


def test_mock_provider_never_uses_network(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("unexpected network access")

    monkeypatch.setattr(httpx, "AsyncClient", fail)
    provider = MockProvider()
    token = run(provider.exchange_code("mock"))
    assert token["sub"] == "mock-member"
    assert run(provider.publish(token["access_token"], token["sub"], "texto")).startswith("mock:")
    with pytest.raises(ProviderRejected):
        run(provider.exchange_code("invalid"))


def install_http_client(monkeypatch, handler):
    original = httpx.AsyncClient

    def factory(**kwargs):
        return original(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


def test_exchange_uses_official_userinfo_and_does_not_leak_secrets(provider, monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path == "/oauth/v2/accessToken":
            return httpx.Response(200, json={"access_token": "secret-token", "expires_in": 3600})
        assert request.url.path == "/v2/userinfo"
        assert request.headers["authorization"] == "Bearer secret-token"
        return httpx.Response(200, json={"sub": "member-1", "name": "Pessoa"})

    install_http_client(monkeypatch, handler)
    result = run(provider.exchange_code("authorization-code"))
    assert result["sub"] == "member-1"
    assert len(requests) == 2


@pytest.mark.parametrize(
    ("status", "headers", "error"),
    [
        (401, {}, ProviderExpired),
        (403, {}, ProviderRejected),
        (408, {}, ProviderUnknown),
        (500, {}, ProviderUnknown),
        (201, {}, ProviderUnknown),
    ],
)
def test_publication_response_classification(provider, monkeypatch, status, headers, error):
    install_http_client(monkeypatch, lambda request: httpx.Response(status, headers=headers))
    with pytest.raises(error) as exc:
        run(provider.publish("sensitive-token", "member-1", "texto"))
    assert "sensitive-token" not in str(exc.value)


def test_publication_timeout_is_unknown(provider, monkeypatch):
    def timeout(request):
        raise httpx.ReadTimeout("sensitive-token", request=request)

    install_http_client(monkeypatch, timeout)
    with pytest.raises(ProviderUnknown) as exc:
        run(provider.publish("sensitive-token", "member-1", "texto"))
    assert "sensitive-token" not in str(exc.value)


def test_publication_sends_expected_member_and_text(provider, monkeypatch):
    import json

    def handler(request):
        assert str(request.url) == "https://api.linkedin.com/v2/ugcPosts"
        body = json.loads(request.content)
        assert body["author"] == "urn:li:person:member-1"
        assert body["specificContent"]["com.linkedin.ugc.ShareContent"]["shareCommentary"]["text"] == "texto aprovado"
        return httpx.Response(201, headers={"X-RestLi-Id": "urn:li:share:1"})

    install_http_client(monkeypatch, handler)
    assert run(provider.publish("token", "member-1", "texto aprovado")) == "urn:li:share:1"
