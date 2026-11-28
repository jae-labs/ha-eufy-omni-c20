"""Mutual-TLS Anker AIoT MQTT client for Eufy Omni C20 (T2280)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import ssl
import tempfile
from collections.abc import Callable
from typing import Any

import paho.mqtt.client as mqtt

from ..const import MODEL_C20
from .cloud import MqttCredentials
from .codec import build_clean_dp_envelope, parse_aiot_dp_report

_LOGGER = logging.getLogger(__name__)


def c20_subscribe_topics(sn: str) -> tuple[str, ...]:
    """Return the four AIoT MQTT inbound topics for a C20 (T2280)."""
    base = f"eufy_home/{MODEL_C20}/{sn}"
    return (
        f"cmd/{base}/res",
        f"biz/{base}/res",
        f"biz/{base}/req",
        f"dt/{base}/param_info",
    )


def c20_command_topic(sn: str) -> str:
    """Return the AIoT MQTT outbound command topic for a C20 (T2280)."""
    return f"cmd/eufy_home/{MODEL_C20}/{sn}/req"


def parse_topic_sn(topic: str) -> str | None:
    """Extract device serial from an AIoT topic (root/category/model/sn/...)."""
    parts = topic.split("/")
    if len(parts) < 5:
        return None
    if parts[0] not in ("cmd", "synq", "biz", "dt"):
        return None
    return parts[3] or None


class EufyMqttClient:
    """Async wrapper around paho-mqtt for Anker AIoT mutual-TLS broker."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        credentials: MqttCredentials,
        device_sns: list[str],
        on_dps: Callable[[str, dict[int, str]], None],
        on_connection_change: Callable[[bool], None] | None = None,
    ) -> None:
        self._loop = loop
        self._creds = credentials
        self._device_sns = list(device_sns)
        self._on_dps = on_dps
        self._on_connection_change = on_connection_change
        self._client: mqtt.Client | None = None
        self._connected = False
        self._connected_event = asyncio.Event()
        self._temp_files: list[str] = []

    @property
    def connected(self) -> bool:
        return self._connected

    def _build_ssl_context(self) -> ssl.SSLContext:
        """Create an SSLContext from PEM strings (blocking; run in executor)."""
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.load_verify_locations(cadata=self._creds.ca_pem)

        cert_path = self._write_secret_temp(self._creds.certificate_pem)
        key_path = self._write_secret_temp(self._creds.private_key)
        ctx.load_cert_chain(certfile=cert_path, keyfile=key_path)
        return ctx

    def _write_secret_temp(self, content: str) -> str:
        fd, path = tempfile.mkstemp(prefix="eufy_c20_", suffix=".pem")
        try:
            os.chmod(path, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
        except Exception:
            os.unlink(path)
            raise
        self._temp_files.append(path)
        return path

    def _cleanup_temp_files(self) -> None:
        while self._temp_files:
            path = self._temp_files.pop()
            with contextlib.suppress(OSError):
                os.unlink(path)

    def _handle_connect(
        self,
        client: mqtt.Client,
        _userdata: Any,
        _flags: Any,
        reason_code: Any,
        _properties: Any = None,
    ) -> None:
        if getattr(reason_code, "is_failure", False):
            _LOGGER.warning("AIoT MQTT connect refused: %s", reason_code)
            return
        self._connected = True
        _LOGGER.debug("Connected to Anker AIoT MQTT broker %s", self._creds.endpoint_addr)
        for sn in self._device_sns:
            for topic in c20_subscribe_topics(sn):
                client.subscribe(topic, qos=1)
        self._loop.call_soon_threadsafe(self._connected_event.set)
        if self._on_connection_change:
            self._loop.call_soon_threadsafe(self._on_connection_change, True)

    def _handle_disconnect(
        self,
        _client: mqtt.Client,
        _userdata: Any,
        _flags: Any,
        reason_code: Any,
        _properties: Any = None,
    ) -> None:
        self._connected = False
        self._loop.call_soon_threadsafe(self._connected_event.clear)
        if self._on_connection_change:
            self._loop.call_soon_threadsafe(self._on_connection_change, False)
        _LOGGER.debug("Disconnected from Anker AIoT MQTT broker: %s", reason_code)

    def _handle_message(
        self,
        _client: mqtt.Client,
        _userdata: Any,
        msg: mqtt.MQTTMessage,
    ) -> None:
        sn = parse_topic_sn(msg.topic)
        if not sn:
            return
        dps = parse_aiot_dp_report(msg.payload)
        if dps:
            self._loop.call_soon_threadsafe(self._on_dps, sn, dps)

    async def start(self, timeout: float = 15.0) -> None:
        """Connect to the Anker AIoT broker and start the background loop."""
        ssl_ctx = await self._loop.run_in_executor(None, self._build_ssl_context)
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=self._creds.thing_name,
            protocol=mqtt.MQTTv311,
            clean_session=True,
        )
        client.tls_set_context(ssl_ctx)
        client.reconnect_delay_set(min_delay=2, max_delay=60)
        client.on_connect = self._handle_connect
        client.on_disconnect = self._handle_disconnect
        client.on_message = self._handle_message

        self._client = client
        self._connected_event.clear()
        await self._loop.run_in_executor(
            None,
            client.connect_async,
            self._creds.endpoint_addr,
            self._creds.endpoint_port,
            60,
        )
        client.loop_start()
        try:
            await asyncio.wait_for(self._connected_event.wait(), timeout=timeout)
        except TimeoutError:
            _LOGGER.warning(
                "Timed out waiting for initial AIoT MQTT connection to %s; will keep retrying in background",
                self._creds.endpoint_addr,
            )

    async def publish_dp(
        self, sn: str, dp: int, value: bool | int | str
    ) -> None:
        """Publish a single DP command to a C20 robot."""
        if not self._client or not self._connected:
            raise ConnectionError("AIoT MQTT client is not connected")
        topic = c20_command_topic(sn)
        envelope = build_clean_dp_envelope(self._creds.user_id, sn, dp, value)
        info = self._client.publish(topic, envelope, qos=1)
        await self._loop.run_in_executor(None, info.wait_for_publish, 10.0)

    async def stop(self) -> None:
        """Disconnect cleanly and remove temporary PEM files."""
        client = self._client
        self._client = None
        self._connected = False
        if client is not None:
            try:
                client.disconnect()
                await self._loop.run_in_executor(None, client.loop_stop)
            except Exception:
                _LOGGER.debug("Ignoring error during MQTT shutdown", exc_info=True)
        self._cleanup_temp_files()
