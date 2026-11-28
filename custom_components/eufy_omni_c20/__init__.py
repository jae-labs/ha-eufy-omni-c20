"""Home Assistant integration for the Eufy Omni C20 (T2280)."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api.cloud import (
    EufyAuthError,
    EufyCloudClient,
    EufyCloudError,
    EufySessionExpiredError,
)
from .const import CONF_COUNTRY, CONF_OPENUDID, CONF_SESSION, DEFAULT_COUNTRY, PLATFORMS
from .coordinator import EufyC20Coordinator

type EufyC20ConfigEntry = ConfigEntry[EufyC20Coordinator]


async def async_setup_entry(
    hass: HomeAssistant, entry: EufyC20ConfigEntry
) -> bool:
    """Set up Eufy Omni C20 from a config entry."""
    session = async_get_clientsession(hass)
    cloud = EufyCloudClient(
        session=session,
        email=entry.data[CONF_EMAIL],
        password=entry.data[CONF_PASSWORD],
        country=entry.data.get(CONF_COUNTRY, DEFAULT_COUNTRY),
        openudid=entry.data.get(CONF_OPENUDID),
        persisted_session=entry.data.get(CONF_SESSION),
    )

    try:
        if not cloud.logged_in:
            result = await cloud.login()
            if result.status != "ok":
                raise ConfigEntryAuthFailed(
                    f"Eufy login requires interactive verification ({result.status})"
                )
            exported = cloud.export_session()
            if exported:
                hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_SESSION: exported}
                )
    except (EufySessionExpiredError, EufyAuthError) as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except EufyCloudError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = EufyC20Coordinator(hass, entry, cloud)
    await coordinator.async_config_entry_first_refresh()
    await coordinator.async_start_mqtt()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: EufyC20ConfigEntry
) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.async_shutdown()
    return unload_ok
