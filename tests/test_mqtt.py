"""Offline unit tests for the MQTT transport using synthetic messages and a fake broker."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from stat import S_IMODE
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from custom_components.eufy_omni_c20.api import mqtt
from custom_components.eufy_omni_c20.api.cloud import MqttCredentials

SN = "test-c20"


class ImmediateLoop:
    """Execute callback/executor work deterministically without IO threads."""

    @staticmethod
    def call_soon_threadsafe(callback, *args):
        return callback(*args)

    @staticmethod
    async def run_in_executor(_executor, callback, *args):
        return callback(*args)


@pytest.fixture
def broker():
    return MqttCredentials(
        endpoint_addr="offline.invalid",
        endpoint_port=8883,
        certificate_pem="synthetic-certificate",
        private_key="synthetic-key",
        ca_pem="synthetic-ca",
        thing_name="test-c20",
        user_id="test-user",
    )


def test_callbacks_validate_topics_and_notify_listener(broker, monkeypatch):
    on_message, on_connection = Mock(), Mock()
    transport = mqtt.EufyMqttClient(ImmediateLoop(), broker, [SN], on_message, on_connection)
    paho = Mock()
    transport._handle_connect(paho, None, None, SimpleNamespace(is_failure=True))
    assert not transport.connected
    paho.subscribe.assert_not_called()
    on_connection.assert_not_called()

    transport._handle_connect(paho, None, None, SimpleNamespace(is_failure=False))
    assert transport.connected
    assert transport._connected_event.is_set()
    assert paho.subscribe.call_args_list == [call(topic, qos=1) for topic in (
        "cmd/eufy_home/T2280/test-c20/res",
        "biz/eufy_home/T2280/test-c20/res",
        "biz/eufy_home/T2280/test-c20/req",
        "dt/eufy_home/T2280/test-c20/param_info",
    )]
    on_connection.assert_called_once_with(True)
    parse = Mock(side_effect=[{}, {163: "72"}])
    monkeypatch.setattr(mqtt, "parse_aiot_dp_report", parse)
    for topic in ("not/a/device", "other/eufy_home/T2280/test-c20/res", "cmd/eufy_home/T2280//res"):
        transport._handle_message(paho, None, SimpleNamespace(topic=topic, payload=b"fake"))
    parse.assert_not_called()
    for payload in (b"nothing", b"battery"):
        transport._handle_message(paho, None, SimpleNamespace(topic="dt/eufy_home/T2280/test-c20/param_info", payload=payload))
    assert parse.call_args_list == [call(b"nothing"), call(b"battery")]
    on_message.assert_called_once_with(SN, {163: "72"})
    transport._handle_disconnect(paho, None, None, "synthetic disconnect")
    assert not transport.connected
    assert not transport._connected_event.is_set()
    assert on_connection.call_args_list == [call(True), call(False)]


@pytest.mark.parametrize("connected", [True, False])
def test_transport_starts_with_verified_tls_context_and_handles_connect_timeout(broker, connected, monkeypatch, caplog):
    paho = Mock()
    create = Mock(return_value=paho)
    monkeypatch.setattr(mqtt.mqtt, "Client", create)
    transport = mqtt.EufyMqttClient(ImmediateLoop(), broker, [SN], Mock())
    context = object()
    monkeypatch.setattr(transport, "_build_ssl_context", Mock(return_value=context))
    if connected:
        paho.loop_start.side_effect = lambda: paho.on_connect(paho, None, None, SimpleNamespace(is_failure=False))
    asyncio.run(transport.start(timeout=1 if connected else 0))
    paho.tls_set_context.assert_called_once_with(context)
    paho.reconnect_delay_set.assert_called_once_with(min_delay=2, max_delay=60)
    paho.connect_async.assert_called_once_with("offline.invalid", 8883, 60)
    paho.loop_start.assert_called_once()
    assert create.call_args.kwargs["client_id"] == broker.thing_name
    assert transport.connected is connected
    assert ("will keep retrying" in caplog.text) is not connected
    if connected:
        asyncio.run(transport.publish_dp(SN, 163, 72))
        assert paho.publish.call_args.args[0] == "cmd/eufy_home/T2280/test-c20/req"
        assert paho.publish.call_args.kwargs == {"qos": 1}
        envelope = json.loads(paho.publish.call_args.args[1])
        payload = json.loads(envelope["payload"])
        assert payload["device_sn"] == SN and payload["account_id"] == broker.user_id
        assert payload["data"] == {"163": 72}
        paho.publish.return_value.wait_for_publish.assert_called_once_with(10.0)
    else:
        with pytest.raises(ConnectionError, match="not connected"):
            asyncio.run(transport.publish_dp(SN, 163, 72))
        paho.publish.assert_not_called()
    asyncio.run(transport.stop())
    paho.disconnect.assert_called_once()
    paho.loop_stop.assert_called_once()
    assert not transport.connected


def test_tls_uses_private_temp_files_and_cleans_them_even_if_shutdown_fails(broker, monkeypatch, tmp_path):
    transport = mqtt.EufyMqttClient(ImmediateLoop(), broker, [SN], Mock())
    context = Mock()
    build = Mock(return_value=context)
    monkeypatch.setattr(mqtt.ssl, "SSLContext", build)
    monkeypatch.setattr(mqtt.tempfile, "tempdir", str(tmp_path))
    assert transport._build_ssl_context() is context
    build.assert_called_once_with(mqtt.ssl.PROTOCOL_TLS_CLIENT)
    assert context.check_hostname is True and context.verify_mode == mqtt.ssl.CERT_REQUIRED
    context.load_verify_locations.assert_called_once_with(cadata="synthetic-ca")
    files = {key: Path(path) for key, path in context.load_cert_chain.call_args.kwargs.items()}
    assert files["certfile"].read_text() == "synthetic-certificate"
    assert files["keyfile"].read_text() == "synthetic-key"
    assert all(S_IMODE(path.stat().st_mode) == 0o600 for path in files.values())
    transport._client = Mock(disconnect=Mock(side_effect=RuntimeError("test close")))
    files["certfile"].unlink()
    asyncio.run(transport.stop())
    asyncio.run(transport.stop())
    assert not files["keyfile"].exists()
    assert transport._client is None


def test_failed_temp_write_removes_synthetic_key_file(broker, monkeypatch, tmp_path):
    transport = mqtt.EufyMqttClient(ImmediateLoop(), broker, [SN], Mock())
    monkeypatch.setattr(mqtt.tempfile, "tempdir", str(tmp_path))
    real_fdopen = mqtt.os.fdopen

    class FailingWriter:
        def __init__(self, fd, mode, encoding):
            self.file = real_fdopen(fd, mode, encoding=encoding)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.file.close()

        def write(self, _):
            raise OSError("test I/O failure")

    monkeypatch.setattr(mqtt.os, "fdopen", FailingWriter)
    with pytest.raises(OSError, match="test I/O failure"):
        transport._write_secret_temp("synthetic-key")
    assert list(tmp_path.iterdir()) == []
    assert transport._temp_files == []


def test_disconnect_without_callback_only_updates_local_connection_state(broker):
    transport = mqtt.EufyMqttClient(ImmediateLoop(), broker, [SN], Mock())
    transport._handle_connect(Mock(), None, None, SimpleNamespace(is_failure=False))
    assert transport.connected
    transport._handle_disconnect(Mock(), None, None, "synthetic shutdown")
    assert not transport.connected
    assert not transport._connected_event.is_set()
