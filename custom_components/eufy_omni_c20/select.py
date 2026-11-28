"""Select platform for Eufy Omni C20 (T2280) cleaning settings."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .entity import EufyC20Entity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import EufyC20ConfigEntry
    from .coordinator import EufyC20Coordinator


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: EufyC20ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up C20 suction, cleaning mode, water flow, and cleaning intensity selects."""
    coordinator = entry.runtime_data
    entities: list[SelectEntity] = []
    for sn in coordinator.data or {}:
        entities.append(EufyC20SuctionSelect(coordinator, sn))
        for setting in ("clean_type", "mop_level", "clean_extent"):
            entities.append(EufyC20CleanSettingSelect(coordinator, sn, setting))
    async_add_entities(entities)


class EufyC20SuctionSelect(EufyC20Entity, SelectEntity):
    """C20 suction level selector (DP 158)."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_name = "Suction level"
    _attr_icon = "mdi:fan"
    _attr_options: ClassVar[list[str]] = ["Quiet", "Standard", "Turbo", "Max"]

    def __init__(self, coordinator: EufyC20Coordinator, sn: str) -> None:
        super().__init__(coordinator, sn)
        self._attr_unique_id = f"{sn}_c20_suction"

    @property
    def current_option(self) -> str | None:
        """Return the robot's currently reported suction level."""
        state = self.c20
        if state is None or state.suction_level not in self._attr_options:
            return None
        return state.suction_level

    async def async_select_option(self, option: str) -> None:
        """Set the robot's suction level."""
        if option not in self._attr_options:
            raise HomeAssistantError(f"Invalid suction level: {option}")
        await self.coordinator.async_set_suction_level(self._sn, option)


class EufyC20CleanSettingSelect(EufyC20Entity, SelectEntity):
    """C20 DP 154 setting selector preserving all other reported fields."""

    _attr_entity_category = EntityCategory.CONFIG
    _SETTINGS: ClassVar[dict[str, tuple[str, str, dict[str, str]]]] = {
        "clean_type": (
            "Cleaning mode",
            "mdi:robot-vacuum",
            {
                "Vacuum only": "sweep",
                "Mop only": "mop",
                "Vacuum and mop": "sweepAndMop",
            },
        ),
        "mop_level": (
            "Water flow",
            "mdi:water",
            {
                "Low": "low",
                "Medium": "middle",
                "High": "high",
            },
        ),
        "clean_extent": (
            "Cleaning intensity",
            "mdi:grid",
            {
                "Normal": "normal",
                "Narrow": "narrow",
                "Quick": "quick",
            },
        ),
    }

    def __init__(
        self, coordinator: EufyC20Coordinator, sn: str, setting: str
    ) -> None:
        super().__init__(coordinator, sn)
        self._setting = setting
        name, icon, choices = self._SETTINGS[setting]
        self._choices = choices
        self._attr_options = list(choices)
        self._attr_name = name
        self._attr_icon = icon
        self._attr_unique_id = f"{sn}_c20_{setting}"

    @property
    def current_option(self) -> str | None:
        """Return the robot's currently reported setting."""
        state = self.c20
        if state is None:
            return None
        value = getattr(state, self._setting, None)
        return next(
            (label for label, raw in self._choices.items() if raw == value),
            None,
        )

    async def async_select_option(self, option: str) -> None:
        """Update this setting while preserving all other reported C20 fields."""
        raw = self._choices.get(option)
        if raw is None:
            raise HomeAssistantError(f"Invalid cleaning setting: {option}")
        if self._setting == "clean_type":
            await self.coordinator.async_set_clean_param(self._sn, clean_type=raw)
        elif self._setting == "mop_level":
            await self.coordinator.async_set_clean_param(self._sn, mop_level=raw)
        else:
            await self.coordinator.async_set_clean_param(self._sn, clean_extent=raw)
