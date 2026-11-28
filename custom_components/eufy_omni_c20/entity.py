"""Base entity for Eufy Omni C20 (T2280)."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api.codec import C20State
from .const import DOMAIN, MODEL_C20
from .coordinator import EufyC20Coordinator


class EufyC20Entity(CoordinatorEntity[EufyC20Coordinator]):
    """Shared base entity bound to a single Eufy Omni C20 serial number."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: EufyC20Coordinator, sn: str) -> None:
        super().__init__(coordinator)
        self._sn = sn

    @property
    def c20(self) -> C20State | None:
        """Return the current decoded state for this C20."""
        return (self.coordinator.data or {}).get(self._sn)

    @property
    def available(self) -> bool:
        """Return True when the coordinator has state for this C20."""
        state = self.c20
        return super().available and state is not None and state.available

    @property
    def device_info(self) -> DeviceInfo:
        """Return HA DeviceInfo for the Omni C20."""
        state = self.c20
        return DeviceInfo(
            identifiers={(DOMAIN, self._sn)},
            manufacturer="eufy",
            model=f"Omni C20 ({MODEL_C20})",
            name=state.name if state else "Eufy Omni C20",
            sw_version=state.firmware_version if state else None,
            serial_number=self._sn,
        )
