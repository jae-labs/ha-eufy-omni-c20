"""Tests for EufyCloudClient session recovery and unique openudid."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

from custom_components.eufy_omni_c20.api.cloud import (
    CODE_SESSION_KICKED,
    EufyCloudClient,
    LoginResult,
)
from custom_components.eufy_omni_c20.api.crypto import SessionKey, encrypt_body


def test_unique_openudid_per_client() -> None:
    c1 = EufyCloudClient(None, "user@example.com", "pw")  # type: ignore[arg-type]
    c2 = EufyCloudClient(None, "user@example.com", "pw")  # type: ignore[arg-type]
    assert len(c1.openudid) == 16
    assert c1.openudid != c2.openudid


def test_post_signed_recovers_from_kicked_token() -> None:
    share_key = "0123456789abcdef0123456789abcdef"
    client = EufyCloudClient(
        None,  # type: ignore[arg-type]
        "user@example.com",
        "pw",
        persisted_session={
            "user_id": "u1",
            "auth_token": "stale-token",
            "region": "us-pr",
            "country": "US",
            "openudid": "1111222233334444",
            "key_ident": "k1",
            "share_key": share_key,
            "token_expires_at": 0,
        },
    )

    calls = 0

    async def fake_http_post(_url, _body, _headers):
        nonlocal calls
        calls += 1
        if calls == 1:
            return 401, {
                "code": CODE_SESSION_KICKED,
                "msg": "token does not exist because it was kicked out",
            }
        return 200, {"code": 0, "data": encrypt_body('{"ok":true}', share_key)}

    async def fake_login():
        client._user_id = "u1"
        client._account_user_id = "u1"
        client._auth_token = "fresh-token"
        client._session_key = SessionKey("k2", share_key, 9999999999.0)
        return LoginResult(status="ok")

    client._http_post = fake_http_post  # type: ignore[method-assign]
    client.login = AsyncMock(side_effect=fake_login)  # type: ignore[method-assign]

    res = asyncio.run(client.post_service("house", "/app/house/get_house_list"))
    assert res == {"ok": True}
    assert client.login.await_count == 1
