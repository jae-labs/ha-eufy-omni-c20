"""Switch platform for Eufy Omni C20 (T2280)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory

from .api.codec import C20State
from .entity import EufyC20Entity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import EufyC20ConfigEntry
    from .coordinator import EufyC20Coordinator


@dataclass(frozen=True, kw_only=True)
class C20SwitchDescription(SwitchEntityDescription):
    """Describes a toggle switch on the Eufy Omni C20."""

    value_fn: Callable[[C20State], bool | None]
    set_fn: Callable[[EufyC20Coordinator, str, bool], Awaitable[None]]


SWITCHES: tuple[C20SwitchDescription, ...] = (
    C20SwitchDescription(
        key="power",
        name="Power",
        icon="mdi:power",
        value_fn=lambda s: s.power,
        set_fn=lambda coord, sn, on: coord.async_set_power(sn, on),
    ),
    C20SwitchDescription(
        key="boost_iq",
        name="BoostIQ",
        icon="mdi:fan-auto",
        entity_category=EntityCategory.CONFIG,
        value_fn=lambda s: s.boost_iq,
        set_fn=lambda coord, sn, on: coord.async_set_boost_iq(sn, on),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: EufyC20ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Eufy Omni C20 switch entities."""
    coordinator = entry.runtime_data
    async_add_entities(
        EufyC20Switch(coordinator, sn, desc)
        for sn in (coordinator.data or {})
        for desc in SWITCHES
    )


class EufyC20Switch(EufyC20Entity, SwitchEntity):
    """Boolean switch backed by an AIoT DP on the Eufy Omni C20."""

    entity_description: C20SwitchDescription

    def __init__(
        self,
        coordinator: EufyC20Coordinator,
        sn: str,
        description: C20SwitchDescription,
    ) -> None:
        super().__init__(coordinator, sn)
        self.entity_description = description
        self._attr_unique_id = f"{sn}_{description.key}"

    @property
    def is_on(self) -> bool | None:
        """Return current toggle state."""
        state = self.c20
        return self.entity_description.value_fn(state) if state else None

    async def async_turn_on(self, **_kwargs: Any) -> None:
        """Turn the switch on."""
        await self.entity_description.set_fn(self.coordinator, self._sn, True)

    async def async_turn_off(self, **_kwargs: Any) -> None:
        """Turn the switch off."""
        await self.entity_description.set_fn(self.coordinator, self._sn, False)
