"""Contract tests for C20 cloud client using only synthetic responses."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call

import pytest

from custom_components.eufy_omni_c20.api import cloud as api
from custom_components.eufy_omni_c20.api.crypto import SessionKey

_SESSION = {
    "user_id": "test-device-user",
    "auth_token": "made-up-token",
    "country": "IE",
    "key_ident": "made-up-id",
    "share_key": "0123456789abcdef0123456789abcdef",
}


@pytest.fixture
def client():
    # The boundary will raise if an unmocked HTTP transaction is attempted.
    session = SimpleNamespace(post=Mock(side_effect=AssertionError("unexpected network IO")))
    return api.EufyCloudClient(session, "unit@example.invalid", "synthetic-password", country="ie", openudid="test-openudid")


def test_persisted_session_validation_and_clearing(client, monkeypatch):
    monkeypatch.setattr(api.time, "time", lambda: 10_000.0)
    assert client.export_session() is None
    assert client.user_id == ""
    assert not client.load_session(None)
    assert not client.load_session({**_SESSION, "country": "US"})
    assert not client.load_session({**_SESSION, "token_expires_at": 10_250})
    assert not client.load_session({**_SESSION, "auth_token": ""})
    assert client.load_session({**_SESSION, "openudid": "test-restored-id", "token_expires_at": 11_000})
    assert client.openudid == "test-restored-id"
    assert client.logged_in
    assert client.export_session() == {
        **_SESSION, "openudid": "test-restored-id", "token_expires_at": 11_000,
        "account_user_id": "test-device-user", "region": "us-pr",
    }
    assert asyncio.run(client.login()).status == "ok"
    client._http.post.assert_not_called()
    client.clear_session()
    assert client.export_session() is None and not client.logged_in


@pytest.mark.parametrize(("reply", "expected"), [('{"ok":true}', {"ok": True}), ("not json", "not json"), ("", "")])
def test_transport_serializes_body_and_handles_non_json_response(client, reply, expected):
    post = MagicMock()
    post.return_value.__aenter__.return_value = SimpleNamespace(status=200, text=AsyncMock(return_value=reply))
    client._http.post = post
    status, actual = asyncio.run(client._http_post("https://offline.invalid", {"example": 1}, {"test": "yes"}))
    assert (status, actual) == (200, expected)
    arguments = post.call_args.kwargs
    assert json.loads(arguments["data"]) == {"example": 1}
    assert arguments["headers"] == {"test": "yes"}
    assert arguments["timeout"].total == 20
    asyncio.run(client._http_post("https://offline.invalid", "raw-test-data", {}))
    assert post.call_args.kwargs["data"] == "raw-test-data"


@pytest.mark.parametrize(("payload", "region", "bootstrap"), [
    ({"data": {"domain": "bootstrap-eu-test.invalid"}}, "eu-pr", "bootstrap-eu-test.invalid"),
    ({"data": {"host": "mega-us-test.invalid"}}, "us-pr", None),
    ({"data": {"server_secret_info": "bootstrap-us-test.invalid"}}, "us-pr", "bootstrap-us-test.invalid"),
    ({"data": []}, "us-pr", None),
    ("unexpected", "us-pr", None),
])
def test_domain_discovery_handles_reports_and_fallback(client, monkeypatch, payload, region, bootstrap):
    transport = AsyncMock(return_value=(200, payload))
    monkeypatch.setattr(client, "_http_post", transport)
    asyncio.run(client.estimate_domain())
    assert client._region == region and client._bootstrap_domain == bootstrap
    assert transport.await_args.args[1] == {"ab": "ie", "mode": 1}


def test_key_rotation_uses_new_key_and_propagates_protocol_failure(client, monkeypatch):
    prepare = Mock(return_value=SimpleNamespace(headers={"test-key": "synthetic"}, encrypted_client_public_key="test-key"))
    finish = Mock(return_value=SessionKey("key", _SESSION["share_key"], 10_001.0))
    monkeypatch.setattr(api.time, "time", lambda: 10_002.0)
    monkeypatch.setattr(api, "prepare_key_exchange", prepare)
    monkeypatch.setattr(api, "finish_key_exchange", finish)
    replies = AsyncMock(side_effect=[(200, {"code": 0, "data": {"server_public_key": "stub-key"}}), (502, "offline")])
    monkeypatch.setattr(client, "_http_post", replies)
    client._bootstrap_domain = "bootstrap.invalid"
    key = asyncio.run(client.ensure_session_key())
    assert asyncio.run(client.ensure_session_key()) is key
    assert replies.await_count == 1
    assert replies.await_args.args[0] == "https://bootstrap.invalid/openapi/oauth/key/exchange"
    assert replies.await_args.args[1] == {"client_public_key": "test-key"}
    finish.assert_called_once_with(prepare.return_value, "stub-key")
    with pytest.raises(api.EufyCloudError, match="offline") as failure:
        asyncio.run(client.ensure_session_key(force=True))
    assert failure.value.status == 502


@pytest.mark.parametrize("reply", [{"code": 1, "msg": "no key"}, {"code": 0, "data": None}, {"code": 0, "data": {}}])
def test_key_exchange_refuses_malformed_success_envelopes(client, monkeypatch, reply):
    monkeypatch.setattr(api, "prepare_key_exchange", Mock(return_value=SimpleNamespace(headers={}, encrypted_client_public_key="synthetic-key")))
    monkeypatch.setattr(client, "_http_post", AsyncMock(return_value=(200, reply)))
    with pytest.raises(api.EufyCloudError) as failure:
        asyncio.run(client.ensure_session_key())
    assert failure.value.status == 200 and client._session_key is None


def test_signed_content_type_retry_then_host_preference_is_remembered(client, monkeypatch):
    client.load_session(_SESSION)
    transport = AsyncMock(side_effect=[
        (400, {"msg": "wrong transport"}),
        (200, {"code": 0, "data": {"ok": True}}),
        (200, {"code": 0, "data": None}),
    ])
    monkeypatch.setattr(client, "_http_post", transport)
    host = "offline.invalid"
    assert asyncio.run(client.post_signed(host, "/test", header_overrides={"category": "fixture"})) == {"ok": True}
    assert asyncio.run(client.post_signed(host, "/test", authed=False)) is None
    headers = [c.args[2] for c in transport.await_args_list]
    assert [h["content-type"] for h in headers] == ["application/json", "text/plain", "text/plain"]
    assert headers[0]["category"] == "fixture"
    assert headers[0]["x-auth-token"] == _SESSION["auth_token"]
    assert "x-auth-token" not in headers[2]


@pytest.mark.parametrize("key_rejected", [True, False])
def test_stale_identity_exercises_single_key_refresh(client, monkeypatch, key_rejected):
    client.load_session(_SESSION)
    initial = client._session_key
    refresh = AsyncMock(side_effect=[initial, api.EufyCloudError("bad key")] if key_rejected else [initial, initial, initial])
    monkeypatch.setattr(client, "ensure_session_key", refresh)
    wire = AsyncMock(side_effect=[
        (401, {"code": api.CODE_IDENTITY_KEY_STALE, "msg": "identity error"}),
        (200, {"code": 0, "data": {"ok": True}}),
    ])
    monkeypatch.setattr(client, "_http_post", wire)
    if key_rejected:
        with pytest.raises(api.EufySessionExpiredError, match="key re-exchange rejected"):
            asyncio.run(client.post_signed("offline.invalid", "/fixture"))
        assert not client.logged_in
    else:
        assert asyncio.run(client.post_signed("offline.invalid", "/fixture")) == {"ok": True}
    assert refresh.await_args_list.count(call(force=True)) == 1


@pytest.mark.parametrize("failure", [api.EufyCloudError("offline"), api.LoginResult("2fa")])
def test_expired_session_is_raised_if_mock_relogin_cannot_complete(client, monkeypatch, failure):
    client.load_session(_SESSION)
    wire = AsyncMock(return_value=(401, {"code": api.CODE_SESSION_KICKED, "msg": "token expired"}))
    login = AsyncMock(side_effect=failure if isinstance(failure, Exception) else None, return_value=failure)
    monkeypatch.setattr(client, "_http_post", wire)
    monkeypatch.setattr(client, "login", login)
    with pytest.raises(api.EufySessionExpiredError, match="token expired"):
        asyncio.run(client.post_service("house", "/fixture"))
    assert not client.logged_in
    login.assert_awaited_once()
    wire.assert_awaited_once()


def test_signed_endpoint_propagates_ordinary_cloud_error(client, monkeypatch):
    client.load_session(_SESSION)
    monkeypatch.setattr(client, "_http_post", AsyncMock(return_value=(503, {"code": "bad", "msg": "unavailable"})))
    with pytest.raises(api.EufyCloudError, match="unavailable") as failure:
        asyncio.run(client.post_signed("offline.invalid", "/passport/fixture", authed=False))
    assert failure.value.status == 503 and failure.value.code is None


@pytest.mark.parametrize("code", [api.CODE_CAPTCHA_REQUIRED, api.CODE_CAPTCHA_WRONG])
def test_login_challenge_state_on_synthetic_server_response(client, monkeypatch, code):
    monkeypatch.setattr(client, "estimate_domain", AsyncMock())
    monkeypatch.setattr(client, "ensure_session_key", AsyncMock())
    monkeypatch.setattr(api, "encrypt_login_password", Mock(return_value=("fixture-public", "fixture-encrypted")))
    signed = AsyncMock(side_effect=[api.EufyCloudError("test challenge", code=code), {"captcha_id": "id-1", "item": "fake-image"}])
    monkeypatch.setattr(client, "post_signed", signed)
    with pytest.raises(api.EufyAuthError, match="No pending captcha"):
        asyncio.run(client.solve_captcha("synthetic-answer"))
    result = asyncio.run(client.login())
    assert result == api.LoginResult("captcha", "fake-image", captcha_retry=(code == api.CODE_CAPTCHA_WRONG))
    assert client._pending_captcha_id == "id-1"
    assert not client._logging_in
    signed.assert_awaited()


def test_login_and_verify_use_synthetic_token_and_rebind_key(client, monkeypatch):
    monkeypatch.setattr(client, "estimate_domain", AsyncMock())
    key = SessionKey("key", _SESSION["share_key"], 1000)
    monkeypatch.setattr(client, "ensure_session_key", AsyncMock(return_value=key))
    monkeypatch.setattr(api, "encrypt_login_password", Mock(return_value=("fixture-public", "fixture-encrypted")))
    signed = AsyncMock(side_effect=[
        {"ap_cloud_user_id": "fixture-cloud", "user_id": "fixture-account", "token": "fixture-first", "fa_info": {"info": "sms"}},
        {},
        {"userId": "fixture-account", "auth_token": "fixture-finished"},
    ])
    monkeypatch.setattr(client, "post_signed", signed)
    client._session_key = key
    assert asyncio.run(client.login(message_type=3)).status == "2fa"
    assert not client.logged_in and client.user_id == "fixture-account"
    assert signed.await_args.args[2]["message_type"] == 3
    assert asyncio.run(client.submit_verify_code("test-code")).status == "ok"
    assert client.logged_in and client.export_session()["auth_token"] == "fixture-finished"
    assert signed.await_args.args[2]["verify_code"] == "test-code"
    client.ensure_session_key.assert_awaited_with(force=True)


@pytest.mark.parametrize("reply", ["unexpected", {"user_id": "fixture"}, api.EufyCloudError("login rejected", status=400)])
def test_bad_login_payload_fails_without_keeping_active_attempt(client, monkeypatch, reply):
    monkeypatch.setattr(client, "estimate_domain", AsyncMock())
    monkeypatch.setattr(client, "ensure_session_key", AsyncMock())
    monkeypatch.setattr(client, "post_signed", AsyncMock(side_effect=reply if isinstance(reply, Exception) else None, return_value=reply))
    with pytest.raises(api.EufyAuthError):
        asyncio.run(client._attempt_login({"email": "unit@example.invalid"}))
    assert not client.logged_in and not client._logging_in


def test_discovery_deduplicates_and_filters_inventory_then_overlays_scalar_snapshots(client, monkeypatch):
    service = AsyncMock(side_effect=[
        {"house_infos": ["ignored", {"house_id": ""}, {"house_id": "house-1"}, {"house_id": "unavailable"}]},
        {"devices": [
            None, {"device_model": "different"}, {"device_model": "T2280"},
            {"device_model": "T2280", "device_sn": "test-c20", "device_name": "Prior entry"},
        ]},
        {"devices": [
            {"device_model": "T2280", "device_sn": "test-c20", "main_sw_version": "test-1.0", "params": [
                {"param_type": 163, "param_value": 58}, None, {"param_type": "163", "param_value": "ignored"},
                {"param_type": 159, "param_value": None},
            ]},
            {"device_model": "T2280", "device_sn": "another", "device_name": "Second"},
        ]},
        api.EufyCloudError("optional house unavailable"),
        {"devices": [
            None, {"device": None}, {"device": {"device_sn": "unknown", "dps": {"163": 17}}},
            {"device": {"device_sn": "another", "dps": "ignored"}},
            {"device": {"device_sn": "test-c20", "dps": {
                "163": 74, "151": True, "159": False, "invalid": 5, "167": [], "168": {}, "154": None,
            }}},
        ]},
    ])
    monkeypatch.setattr(client, "post_service", service)
    inventory = asyncio.run(client.get_c20_devices())
    assert len(inventory) == 2
    devices = {d.sn: d for d in inventory}
    assert set(devices) == {"test-c20", "another"}
    assert devices["test-c20"] == api.C20DeviceInfo(
        "test-c20", "Eufy Omni C20", "T2280", firmware_version="test-1.0",
        initial_dps={163: "74", 151: "1", 159: "0"},
    )
    assert devices["another"].name == "Second" and devices["another"].firmware_version is None
    assert service.await_args_list[1:4] == [
        call("house", "/app/house/get_devs_list", {}),
        call("house", "/app/house/get_devs_list", {"house_id": "house-1"}),
        call("house", "/app/house/get_devs_list", {"house_id": "unavailable"}),
    ]


@pytest.mark.parametrize("scope", ["house", "inventory", "overlay"])
def test_discovery_never_swallows_expired_sessions(client, monkeypatch, scope):
    success = [{"house_infos": []}, {"devices": [{"device_model": "T2280", "device_sn": "test"}]}, {"devices": []}]
    success[["house", "inventory", "overlay"].index(scope)] = api.EufySessionExpiredError("synthetic expiry")
    monkeypatch.setattr(client, "post_service", AsyncMock(side_effect=success))
    with pytest.raises(api.EufySessionExpiredError, match="synthetic expiry"):
        asyncio.run(client.get_c20_devices())


def test_discovery_survives_optional_lookup_failures(client, monkeypatch):
    service = AsyncMock(side_effect=[
        api.EufyCloudError("house list unavailable"),
        {"devices": [{"device_model": "T2280", "device_sn": "test"}]},
        api.EufyCloudError("no overlay"),
    ])
    monkeypatch.setattr(client, "post_service", service)
    assert [d.sn for d in asyncio.run(client.get_c20_devices())] == ["test"]
    assert service.await_args_list[1] == call("house", "/app/house/get_devs_list", {})


@pytest.mark.parametrize("explicit", [True, False])
def test_mqtt_info_validates_required_endpoint_and_uses_safe_defaults(client, monkeypatch, explicit):
    client.load_session(_SESSION)
    fields = {
        "endpoint_addr": "offline.invalid", "certificate_pem": "synthetic-cert",
        "private_key": "synthetic-key", "aws_root_ca1_pem": "synthetic-ca",
    }
    if explicit:
        fields.update(endpoint_port="18883", thing_name="test-thing", user_id="test-mqtt-user")
    service = AsyncMock(side_effect=[fields, {"endpoint_port": 8883}, "bad"])
    monkeypatch.setattr(client, "post_service", service)
    mqtt = asyncio.run(client.get_mqtt_credentials())
    assert mqtt.endpoint_addr == "offline.invalid"
    assert mqtt.endpoint_port == (18883 if explicit else 8883)
    assert mqtt.thing_name == ("test-thing" if explicit else "test-device-user-eufy_mega")
    assert mqtt.user_id == ("test-mqtt-user" if explicit else "test-device-user")
    for _ in range(2):
        with pytest.raises(api.EufyCloudError, match="invalid credentials"):
            asyncio.run(client.get_mqtt_credentials())


def test_repeated_retryable_content_type_error_is_bounded(client, monkeypatch):
    client.load_session(_SESSION)
    wire = AsyncMock(return_value=(400, {"code": 123, "msg": "transport fixture rejected"}))
    monkeypatch.setattr(client, "_http_post", wire)
    with pytest.raises(api.EufyCloudError, match="transport fixture rejected"):
        asyncio.run(client.post_signed("offline.invalid", "/fixture"))
    assert [row.args[2]["content-type"] for row in wire.await_args_list] == ["application/json", "text/plain"]


def test_relogin_is_not_nested_during_a_synthetic_login(client, monkeypatch):
    client.load_session(_SESSION)
    client._logging_in = True
    wire = AsyncMock(return_value=(401, {"code": api.CODE_SESSION_KICKED, "msg": "token expired"}))
    login = AsyncMock()
    monkeypatch.setattr(client, "_http_post", wire)
    monkeypatch.setattr(client, "login", login)
    with pytest.raises(api.EufySessionExpiredError):
        asyncio.run(client.post_signed("offline.invalid", "/fixture"))
    login.assert_not_awaited()
    assert not client.logged_in


def test_captcha_answer_consumes_only_a_synthetic_pending_challenge(client, monkeypatch):
    client._pending_captcha_id = "fixture-id"
    monkeypatch.setattr(api, "encrypt_login_password", Mock(return_value=("fixture-public", "fixture-encrypted")))
    result = api.LoginResult("ok")
    attempt = AsyncMock(return_value=result)
    monkeypatch.setattr(client, "_attempt_login", attempt)
    assert asyncio.run(client.solve_captcha("fixture-answer", message_type=3)) is result
    assert attempt.await_args.args[0]["captcha_id"] == "fixture-id"
    assert attempt.await_args.args[0]["answer"] == "fixture-answer"
    assert attempt.await_args.args[1] == 3


def test_empty_inventory_skips_overlay_when_house_payload_is_unusable(client, monkeypatch):
    service = AsyncMock(side_effect=[[], "unexpected"])
    monkeypatch.setattr(client, "post_service", service)
    assert asyncio.run(client.get_c20_devices()) == []
    assert service.await_args_list == [
        call("house", "/app/house/get_house_list"),
        call("house", "/app/house/get_devs_list", {}),
    ]
