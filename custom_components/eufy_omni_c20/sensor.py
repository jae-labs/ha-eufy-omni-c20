"""Sensor platform for Eufy Omni C20 (T2280)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfArea,
    UnitOfTime,
)

from .api.codec import C20State
from .entity import EufyC20Entity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import EufyC20ConfigEntry
    from .coordinator import EufyC20Coordinator


@dataclass(frozen=True, kw_only=True)
class C20SensorDescription(SensorEntityDescription):
    """Describes a Eufy Omni C20 sensor."""

    value_fn: Callable[[C20State], Any]


SENSORS: tuple[C20SensorDescription, ...] = (
    C20SensorDescription(
        key="battery",
        name="Battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.battery,
    ),
    C20SensorDescription(
        key="charge_state",
        name="Charge state",
        icon="mdi:battery-charging",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.charge_state,
    ),
    C20SensorDescription(
        key="dock_state",
        name="Dock state",
        icon="mdi:home-circle",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.dock_state,
    ),
    C20SensorDescription(
        key="trigger_source",
        name="Last trigger",
        icon="mdi:gesture-tap",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.trigger_source,
    ),
    C20SensorDescription(
        key="session_duration",
        name="Last clean duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.session_duration,
    ),
    C20SensorDescription(
        key="session_area",
        name="Last clean area",
        native_unit_of_measurement=UnitOfArea.SQUARE_METERS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:texture-box",
        value_fn=lambda s: s.session_area,
    ),
    C20SensorDescription(
        key="lifetime_duration",
        name="Lifetime clean duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.lifetime_duration,
    ),
    C20SensorDescription(
        key="lifetime_area",
        name="Lifetime clean area",
        native_unit_of_measurement=UnitOfArea.SQUARE_METERS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:texture-box",
        value_fn=lambda s: s.lifetime_area,
    ),
    C20SensorDescription(
        key="lifetime_clean_count",
        name="Lifetime clean count",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:counter",
        value_fn=lambda s: s.lifetime_clean_count,
    ),
    C20SensorDescription(
        key="fault_code",
        name="Fault code",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:alert-circle-outline",
        value_fn=lambda s: s.fault_code,
    ),
    C20SensorDescription(
        key="wifi_signal",
        name="Wi-Fi signal",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:wifi",
        value_fn=lambda s: s.wifi_signal,
    ),
    C20SensorDescription(
        key="volume",
        name="Speaker volume",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:volume-high",
        value_fn=lambda s: s.volume,
    ),
    C20SensorDescription(
        key="carpet_strategy",
        name="Carpet strategy",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:rug",
        value_fn=lambda s: s.carpet_strategy,
    ),
    C20SensorDescription(
        key="clean_times",
        name="Clean passes",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:repeat",
        value_fn=lambda s: s.clean_times,
    ),
    C20SensorDescription(
        key="clean_strategy_version",
        name="Clean strategy version",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:tag-outline",
        value_fn=lambda s: s.clean_strategy_version,
    ),
    C20SensorDescription(
        key="dust_bag_hours",
        name="Dust bag hours",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:sack",
        value_fn=lambda s: s.dust_bag_hours,
    ),
    C20SensorDescription(
        key="filter_hours",
        name="Filter hours",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:air-filter",
        value_fn=lambda s: s.filter_hours,
    ),
    C20SensorDescription(
        key="mop_hours",
        name="Mop hours",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:water",
        value_fn=lambda s: s.mop_hours,
    ),
    C20SensorDescription(
        key="rolling_brush_hours",
        name="Rolling brush hours",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:broom",
        value_fn=lambda s: s.rolling_brush_hours,
    ),
    C20SensorDescription(
        key="side_brush_hours",
        name="Side brush hours",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:broom",
        value_fn=lambda s: s.side_brush_hours,
    ),
    C20SensorDescription(
        key="scraper_hours",
        name="Scraper hours",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:wiper",
        value_fn=lambda s: s.scraper_hours,
    ),
    C20SensorDescription(
        key="sensor_hours",
        name="Sensor hours",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:eye-outline",
        value_fn=lambda s: s.sensor_hours,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: EufyC20ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Eufy Omni C20 sensor entities."""
    coordinator = entry.runtime_data
    async_add_entities(
        EufyC20Sensor(coordinator, sn, desc)
        for sn in (coordinator.data or {})
        for desc in SENSORS
    )


class EufyC20Sensor(EufyC20Entity, SensorEntity):
    """Sensor entity backed by a C20State attribute."""

    entity_description: C20SensorDescription

    def __init__(
        self,
        coordinator: EufyC20Coordinator,
        sn: str,
        description: C20SensorDescription,
    ) -> None:
        super().__init__(coordinator, sn)
        self.entity_description = description
        self._attr_unique_id = f"{sn}_{description.key}"

    @property
    def native_value(self) -> Any:
        """Return the sensor value."""
        state = self.c20
        return self.entity_description.value_fn(state) if state else None
