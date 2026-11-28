"""DataUpdateCoordinator for Eufy Omni C20 (T2280)."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api.cloud import (
    EufyCloudClient,
    EufyCloudError,
    EufySessionExpiredError,
)
from .api.codec import (
    MODE_CTRL_METHOD_PAUSE_TASK,
    MODE_CTRL_METHOD_RESUME_TASK,
    MODE_CTRL_METHOD_START_GOHOME,
    STATION_CMD_DRY_MOPS,
    STATION_CMD_EMPTY_DUST,
    STATION_CMD_WASH_MOPS,
    SUCTION_TO_ID,
    C20State,
    encode_auto_clean,
    encode_mode_ctrl,
    encode_station_command,
    preserve_c20_clean_param,
)
from .api.mqtt import EufyMqttClient
from .const import (
    CONF_OPENUDID,
    CONF_SESSION,
    DOMAIN,
    DP_BOOST_IQ,
    DP_CLEAN_PARAM,
    DP_DOCK,
    DP_LOCATE,
    DP_MODE_CTRL,
    DP_POWER,
    DP_SUCTION,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__name__)
_POLL_INTERVAL = timedelta(minutes=5)


class EufyC20Coordinator(DataUpdateCoordinator[dict[str, C20State]]):
    """Manage C20 device state from cloud snapshots and live AIoT MQTT push."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        cloud: EufyCloudClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=_POLL_INTERVAL,
        )
        self.config_entry = entry
        self.cloud = cloud
        self._mqtt: EufyMqttClient | None = None
        self._seq = 111
        self._clean_param_locks: dict[str, asyncio.Lock] = {}

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _persist_session(self) -> None:
        exported = self.cloud.export_session()
        if exported and (
            exported != self.config_entry.data.get(CONF_SESSION)
            or self.cloud.openudid != self.config_entry.data.get(CONF_OPENUDID)
        ):
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data={
                    **self.config_entry.data,
                    CONF_OPENUDID: self.cloud.openudid,
                    CONF_SESSION: exported,
                },
            )

    async def _async_update_data(self) -> dict[str, C20State]:
        """Refresh C20 inventory and cloud DP snapshots."""
        try:
            devices = await self.cloud.get_c20_devices()
        except EufySessionExpiredError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except EufyCloudError as err:
            raise UpdateFailed(str(err)) from err

        self._persist_session()

        existing = self.data or {}
        states: dict[str, C20State] = {}
        for dev in devices:
            state = existing.get(dev.sn) or C20State(
                sn=dev.sn,
                name=dev.name,
                firmware_version=dev.firmware_version,
            )
            state.name = dev.name
            if dev.firmware_version:
                state.firmware_version = dev.firmware_version
            if dev.initial_dps:
                state.apply_dps(dev.initial_dps)
            states[dev.sn] = state
        return states

    async def async_start_mqtt(self) -> None:
        """Connect to the Anker AIoT MQTT broker for realtime C20 updates."""
        if not self.data:
            return
        try:
            creds = await self.cloud.get_mqtt_credentials()
        except EufySessionExpiredError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except EufyCloudError as err:
            _LOGGER.warning("Could not fetch MQTT credentials: %s", err)
            return

        self._mqtt = EufyMqttClient(
            loop=self.hass.loop,
            credentials=creds,
            device_sns=list(self.data),
            on_dps=self._handle_mqtt_dps,
            on_connection_change=self._handle_mqtt_connection,
        )
        await self._mqtt.start()

    @callback
    def _handle_mqtt_dps(self, sn: str, dps: dict[int, str]) -> None:
        """Apply incoming MQTT DP updates and notify HA entities."""
        if not self.data or sn not in self.data:
            return
        state = self.data[sn]
        if state.apply_dps(dps):
            self.async_set_updated_data(dict(self.data))

    @callback
    def _handle_mqtt_connection(self, connected: bool) -> None:
        _LOGGER.debug("Eufy Omni C20 MQTT connected=%s", connected)

    async def async_shutdown(self) -> None:
        """Stop the MQTT client cleanly."""
        if self._mqtt is not None:
            await self._mqtt.stop()
            self._mqtt = None

    async def _async_publish_dp(
        self, sn: str, dp: int, value: bool | int | str
    ) -> None:
        if not self._mqtt or not self._mqtt.connected:
            raise HomeAssistantError("Eufy Omni C20 MQTT connection is not active")
        try:
            await self._mqtt.publish_dp(sn, dp, value)
        except Exception as err:
            raise HomeAssistantError(f"Failed to send command to C20: {err}") from err

    # ── Robot commands ──────────────────────────────────────────────────────────

    async def async_start_cleaning(self, sn: str) -> None:
        """Start an auto-clean run (DP 152 method 0, clean_times=1)."""
        await self._async_publish_dp(
            sn, DP_MODE_CTRL, encode_auto_clean(self._next_seq())
        )

    async def async_resume_cleaning(self, sn: str) -> None:
        """Resume a paused cleaning job (DP 152 method 14)."""
        await self._async_publish_dp(
            sn,
            DP_MODE_CTRL,
            encode_mode_ctrl(MODE_CTRL_METHOD_RESUME_TASK, self._next_seq()),
        )

    async def async_pause_cleaning(self, sn: str) -> None:
        """Pause the current cleaning job (DP 152 method 13)."""
        await self._async_publish_dp(
            sn,
            DP_MODE_CTRL,
            encode_mode_ctrl(MODE_CTRL_METHOD_PAUSE_TASK, self._next_seq()),
        )

    async def async_return_to_dock(self, sn: str) -> None:
        """Return the robot to its dock (DP 152 method 6)."""
        await self._async_publish_dp(
            sn,
            DP_MODE_CTRL,
            encode_mode_ctrl(MODE_CTRL_METHOD_START_GOHOME, self._next_seq()),
        )

    async def async_locate(self, sn: str) -> None:
        """Trigger find-robot beep (DP 160)."""
        await self._async_publish_dp(sn, DP_LOCATE, True)

    async def async_set_power(self, sn: str, on: bool) -> None:
        """Turn robot power on or off (DP 151)."""
        await self._async_publish_dp(sn, DP_POWER, on)

    async def async_set_boost_iq(self, sn: str, on: bool) -> None:
        """Enable or disable BoostIQ auto-suction (DP 159)."""
        await self._async_publish_dp(sn, DP_BOOST_IQ, on)

    async def async_empty_dust(self, sn: str) -> None:
        """Empty the robot dust bin into the Omni dock (DP 173)."""
        await self._async_publish_dp(
            sn, DP_DOCK, encode_station_command(STATION_CMD_EMPTY_DUST)
        )

    async def async_wash_mops(self, sn: str) -> None:
        """Wash the mops in the Omni dock (DP 173)."""
        await self._async_publish_dp(
            sn, DP_DOCK, encode_station_command(STATION_CMD_WASH_MOPS)
        )

    async def async_dry_mops(self, sn: str) -> None:
        """Dry the mops in the Omni dock (DP 173)."""
        await self._async_publish_dp(
            sn, DP_DOCK, encode_station_command(STATION_CMD_DRY_MOPS)
        )

    async def async_set_suction_level(self, sn: str, level: str) -> None:
        """Set suction fan speed (DP 158)."""
        wire_id = SUCTION_TO_ID.get(level)
        if wire_id is None:
            raise HomeAssistantError(f"Unsupported suction level: {level}")
        await self._async_publish_dp(sn, DP_SUCTION, wire_id)

    async def async_set_clean_param(
        self,
        sn: str,
        *,
        clean_type: str | None = None,
        clean_extent: str | None = None,
        mop_level: str | None = None,
    ) -> None:
        """Update C20 DP 154 setting while preserving all other reported fields."""
        lock = self._clean_param_locks.setdefault(sn, asyncio.Lock())
        async with lock:
            state = (self.data or {}).get(sn)
            if state is None:
                raise HomeAssistantError("C20 device not found")

            cur_type = state.clean_type
            cur_extent = state.clean_extent
            cur_level = state.mop_level
            if (
                cur_type not in ("sweep", "mop", "sweepAndMop")
                or cur_extent not in ("normal", "narrow", "quick")
                or cur_level not in ("low", "middle", "high")
                or not state.raw_clean_param
            ):
                raise HomeAssistantError(
                    "Wait for the robot to report its settings before changing them"
                )

            target_type = cur_type
            target_extent = cur_extent
            target_level = cur_level

            if mop_level is not None:
                if cur_type == "sweep":
                    raise HomeAssistantError(
                        "Select a mopping mode before changing water flow"
                    )
                target_level = mop_level
            elif clean_type is not None:
                target_type = clean_type
            elif clean_extent is not None:
                target_extent = clean_extent
            else:
                return

            try:
                encoded = preserve_c20_clean_param(
                    state.raw_clean_param, target_type, target_extent, target_level
                )
            except ValueError as err:
                raise HomeAssistantError(str(err)) from err

            await self._async_publish_dp(sn, DP_CLEAN_PARAM, encoded)
