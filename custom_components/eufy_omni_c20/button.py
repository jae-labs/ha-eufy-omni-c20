"""Button platform for Eufy Omni C20 (T2280) robot and Omni dock actions."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription

from .entity import EufyC20Entity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import EufyC20ConfigEntry
    from .coordinator import EufyC20Coordinator


@dataclass(frozen=True, kw_only=True)
class C20ButtonDescription(ButtonEntityDescription):
    """Describes an action button on the Eufy Omni C20."""

    press_fn: Callable[[EufyC20Coordinator, str], Awaitable[None]]


BUTTONS: tuple[C20ButtonDescription, ...] = (
    C20ButtonDescription(
        key="start_cleaning",
        name="Start cleaning",
        icon="mdi:play",
        press_fn=lambda coord, sn: coord.async_start_cleaning(sn),
    ),
    C20ButtonDescription(
        key="pause_cleaning",
        name="Pause cleaning",
        icon="mdi:pause",
        press_fn=lambda coord, sn: coord.async_pause_cleaning(sn),
    ),
    C20ButtonDescription(
        key="resume_cleaning",
        name="Resume cleaning",
        icon="mdi:play-pause",
        press_fn=lambda coord, sn: coord.async_resume_cleaning(sn),
    ),
    C20ButtonDescription(
        key="return_to_dock",
        name="Return to dock",
        icon="mdi:home-map-marker",
        press_fn=lambda coord, sn: coord.async_return_to_dock(sn),
    ),
    C20ButtonDescription(
        key="locate",
        name="Locate",
        icon="mdi:map-marker-radius",
        press_fn=lambda coord, sn: coord.async_locate(sn),
    ),
    C20ButtonDescription(
        key="empty_dust",
        name="Empty dust",
        icon="mdi:delete-empty",
        press_fn=lambda coord, sn: coord.async_empty_dust(sn),
    ),
    C20ButtonDescription(
        key="wash_mops",
        name="Wash mops",
        icon="mdi:water-sync",
        press_fn=lambda coord, sn: coord.async_wash_mops(sn),
    ),
    C20ButtonDescription(
        key="dry_mops",
        name="Dry mops",
        icon="mdi:hair-dryer",
        press_fn=lambda coord, sn: coord.async_dry_mops(sn),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: EufyC20ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Eufy Omni C20 control buttons."""
    coordinator = entry.runtime_data
    async_add_entities(
        EufyC20Button(coordinator, sn, desc)
        for sn in (coordinator.data or {})
        for desc in BUTTONS
    )


class EufyC20Button(EufyC20Entity, ButtonEntity):
    """One-shot action button for the Eufy Omni C20."""

    entity_description: C20ButtonDescription

    def __init__(
        self,
        coordinator: EufyC20Coordinator,
        sn: str,
        description: C20ButtonDescription,
    ) -> None:
        super().__init__(coordinator, sn)
        self.entity_description = description
        self._attr_unique_id = f"{sn}_{description.key}"

    async def async_press(self) -> None:
        """Dispatch the button action over AIoT MQTT."""
        await self.entity_description.press_fn(self.coordinator, self._sn)
