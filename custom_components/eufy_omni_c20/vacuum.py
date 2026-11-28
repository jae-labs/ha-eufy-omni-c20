"""Vacuum platform for Eufy Omni C20 (T2280)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.vacuum import (
    StateVacuumEntity,
    VacuumActivity,
    VacuumEntityFeature,
)

from .entity import EufyC20Entity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import EufyC20ConfigEntry
    from .coordinator import EufyC20Coordinator

_ACTIVITIES: dict[str, VacuumActivity] = {
    activity.value: activity for activity in VacuumActivity
}
_FAN_SPEEDS: list[str] = ["Quiet", "Standard", "Turbo", "Max"]


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: EufyC20ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Eufy Omni C20 vacuum entities."""
    coordinator = entry.runtime_data
    async_add_entities(
        EufyC20Vacuum(coordinator, sn) for sn in (coordinator.data or {})
    )


class EufyC20Vacuum(EufyC20Entity, StateVacuumEntity):
    """Native Home Assistant vacuum entity for the Eufy Omni C20."""

    _attr_name = None
    _attr_fan_speed_list = _FAN_SPEEDS
    _attr_supported_features = (
        VacuumEntityFeature.STATE
        | VacuumEntityFeature.START
        | VacuumEntityFeature.PAUSE
        | VacuumEntityFeature.RETURN_HOME
        | VacuumEntityFeature.LOCATE
        | VacuumEntityFeature.FAN_SPEED
    )

    def __init__(self, coordinator: EufyC20Coordinator, sn: str) -> None:
        super().__init__(coordinator, sn)
        self._attr_unique_id = f"{sn}_vacuum"

    @property
    def activity(self) -> VacuumActivity | None:
        """Return current vacuum activity."""
        state = self.c20
        if state is None or state.activity is None:
            return None
        return _ACTIVITIES.get(state.activity)

    @property
    def fan_speed(self) -> str | None:
        """Return current suction level."""
        state = self.c20
        return state.suction_level if state else None

    async def async_start(self) -> None:
        """Resume a paused job or start a new auto-clean."""
        if self.activity == VacuumActivity.PAUSED:
            await self.coordinator.async_resume_cleaning(self._sn)
        else:
            await self.coordinator.async_start_cleaning(self._sn)

    async def async_pause(self) -> None:
        """Pause cleaning."""
        await self.coordinator.async_pause_cleaning(self._sn)

    async def async_return_to_base(self, **_kwargs: Any) -> None:
        """Send the C20 back to its dock."""
        await self.coordinator.async_return_to_dock(self._sn)

    async def async_locate(self, **_kwargs: Any) -> None:
        """Make the C20 beep."""
        await self.coordinator.async_locate(self._sn)

    async def async_set_fan_speed(self, fan_speed: str, **_kwargs: Any) -> None:
        """Set the C20 suction level."""
        await self.coordinator.async_set_suction_level(self._sn, fan_speed)
