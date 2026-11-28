"""Binary sensor platform for Eufy Omni C20 (T2280)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory

from .api.codec import C20State
from .entity import EufyC20Entity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import EufyC20ConfigEntry
    from .coordinator import EufyC20Coordinator


@dataclass(frozen=True, kw_only=True)
class C20BinarySensorDescription(BinarySensorEntityDescription):
    """Describes a Eufy Omni C20 binary sensor."""

    value_fn: Callable[[C20State], bool | None]


BINARY_SENSORS: tuple[C20BinarySensorDescription, ...] = (
    C20BinarySensorDescription(
        key="has_valid_map",
        name="Has valid map",
        icon="mdi:map-check",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.has_valid_map,
    ),
    C20BinarySensorDescription(
        key="mop_corner_clean",
        name="Mop corner clean",
        icon="mdi:vector-square",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.mop_corner_clean,
    ),
    C20BinarySensorDescription(
        key="child_lock",
        name="Child lock",
        icon="mdi:lock-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.child_lock,
    ),
    C20BinarySensorDescription(
        key="multi_map",
        name="Multi-map",
        icon="mdi:layers-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.multi_map,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: EufyC20ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Eufy Omni C20 binary sensor entities."""
    coordinator = entry.runtime_data
    async_add_entities(
        EufyC20BinarySensor(coordinator, sn, desc)
        for sn in (coordinator.data or {})
        for desc in BINARY_SENSORS
    )


class EufyC20BinarySensor(EufyC20Entity, BinarySensorEntity):
    """Binary sensor backed by a C20State boolean attribute."""

    entity_description: C20BinarySensorDescription

    def __init__(
        self,
        coordinator: EufyC20Coordinator,
        sn: str,
        description: C20BinarySensorDescription,
    ) -> None:
        super().__init__(coordinator, sn)
        self.entity_description = description
        self._attr_unique_id = f"{sn}_{description.key}"

    @property
    def is_on(self) -> bool | None:
        """Return the boolean state."""
        state = self.c20
        return self.entity_description.value_fn(state) if state else None
