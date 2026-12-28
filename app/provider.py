"""OAuth and text-sharing adapters; credentials never appear in errors."""

from urllib.parse import urlencode
from uuid import uuid4

import httpx


class ProviderError(Exception):
    """Base error safe to show without exposing remote responses or secrets."""


class ProviderExpired(ProviderError):
    """The member must reconnect the LinkedIn account."""


class ProviderRejected(ProviderError):
    """A request was definitively rejected or cannot be prepared."""


class ProviderUnknown(ProviderError):
    """A publication might have been accepted and needs manual verification."""


class LinkedInProvider:
    def __init__(self, client_id: str, client_secret: str, redirect_uri: str):
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri

    async def authorization_url(self, state: str) -> str:
        query = urlencode({
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "state": state,
            "scope": "openid profile w_member_social",
        })
        return f"https://www.linkedin.com/oauth/v2/authorization?{query}"

    async def exchange_code(self, code: str) -> dict:
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
                response = await client.post(
                    "https://www.linkedin.com/oauth/v2/accessToken",
                    data={
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": self.redirect_uri,
                        "client_id": self.client_id,
                        "client_secret": self.client_secret,
                    },
                )
                if response.status_code != 200:
                    raise ProviderRejected("Não foi possível conectar ao LinkedIn.")
                token_data = response.json()
                access_token = token_data["access_token"]
                expires_in = int(token_data["expires_in"])
                if not isinstance(access_token, str) or not access_token or expires_in <= 0:
                    raise ValueError("Invalid token response")
                profile = await client.get(
                    "https://api.linkedin.com/v2/userinfo",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if profile.status_code != 200:
                    raise ProviderRejected("Não foi possível identificar o perfil LinkedIn.")
                profile_data = profile.json()
                sub = profile_data["sub"]
                name = profile_data.get("name") or "Perfil LinkedIn"
                if not isinstance(sub, str) or not sub or not isinstance(name, str):
                    raise ValueError("Invalid profile response")
        except ProviderError:
            raise
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            raise ProviderRejected("Não foi possível conectar ao LinkedIn.") from None
        return {"access_token": access_token, "expires_in": expires_in, "sub": sub, "name": name}

    async def publish(self, access_token: str, sub: str, text: str) -> str:
        body = {
            "author": f"urn:li:person:{sub}",
            "lifecycleState": "PUBLISHED",
            "specificContent": {
                "com.linkedin.ugc.ShareContent": {
                    "shareCommentary": {"text": text},
                    "shareMediaCategory": "NONE",
                }
            },
            "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"},
        }
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
                response = await client.post(
                    "https://api.linkedin.com/v2/ugcPosts",
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "X-Restli-Protocol-Version": "2.0.0",
                    },
                    json=body,
                )
        except httpx.HTTPError:
            # A transport error does not prove that the remote service did not
            # receive or process the request.
            raise ProviderUnknown("Resultado da publicação desconhecido; verifique manualmente.") from None

        if response.status_code == 401:
            raise ProviderExpired("A conexão com o LinkedIn expirou; reconecte a conta.")
        if response.status_code == 201:
            post_id = response.headers.get("X-RestLi-Id")
            if post_id:
                return post_id
            raise ProviderUnknown("Publicação sem identificador; verifique manualmente.")
        if 400 <= response.status_code < 500 and response.status_code != 408:
            raise ProviderRejected("O LinkedIn rejeitou a publicação.")
        # Includes 408, unexpected success/redirect responses, and server errors.
        raise ProviderUnknown("Resultado da publicação desconhecido; verifique manualmente.")


class MockProvider:
    """Local provider that never makes an external request."""

    async def authorization_url(self, state: str) -> str:
        return "/auth/linkedin/callback?" + urlencode({"code": "mock", "state": state})

    async def exchange_code(self, code: str) -> dict:
        if code != "mock":
            raise ProviderRejected("Não foi possível conectar ao provedor simulado.")
        return {
            "access_token": "mock-access-token",
            "expires_in": 3600,
            "sub": "mock-member",
            "name": "Perfil simulado",
        }

    async def publish(self, access_token: str, sub: str, text: str) -> str:
        return f"mock:{uuid4()}"
