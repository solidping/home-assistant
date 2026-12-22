"""The SolidPing integration."""

from __future__ import annotations

import logging

from homeassistant.const import CONF_TOKEN, CONF_URL, CONF_VERIFY_SSL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import SolidPingAuthError, SolidPingClient, SolidPingError
from .const import CONF_HEARTBEAT, CONF_HEARTBEAT_CHECK, DOMAIN
from .coordinator import (
    SolidPingConfigEntry,
    SolidPingCoordinator,
    SolidPingRuntimeData,
    SolidPingUptimeCoordinator,
)
from .heartbeat import async_setup_heartbeat
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.EVENT, Platform.SENSOR, Platform.SWITCH]


def _client(hass: HomeAssistant, entry: SolidPingConfigEntry) -> SolidPingClient:
    return SolidPingClient(
        async_get_clientsession(hass, verify_ssl=entry.data[CONF_VERIFY_SSL]),
        entry.data[CONF_URL],
        entry.data[CONF_TOKEN],
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SolidPingConfigEntry) -> bool:
    """Set up an organization."""
    client = _client(hass, entry)
    try:
        org = await client.async_identify()
    except SolidPingAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except SolidPingError as err:
        raise ConfigEntryNotReady(str(err)) from err

    # Before the first refresh, which leaves the heartbeat check out.
    await async_setup_heartbeat(hass, entry, client)

    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, org["uid"])},
        name=org.get("name") or org["slug"],
        manufacturer="SolidPing",
        model="Organization",
        entry_type=dr.DeviceEntryType.SERVICE,
        configuration_url=f"{entry.data[CONF_URL]}/d/orgs/{org['slug']}",
    )

    coordinator = SolidPingCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    uptime = SolidPingUptimeCoordinator(hass, entry, client)
    entry.runtime_data = SolidPingRuntimeData(
        client, org, device.id, coordinator, uptime
    )

    @callback
    def _remove_deleted_checks() -> None:
        devices = dr.async_get(hass)
        known = {org["uid"], *coordinator.data.checks}
        for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
            if not any(d == DOMAIN and uid in known for d, uid in device.identifiers):
                devices.async_remove_device(device.id)

    _remove_deleted_checks()
    entry.async_on_unload(coordinator.async_add_listener(_remove_deleted_checks))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_create_background_task(
        hass, coordinator.async_listen(), "solidping live updates"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SolidPingConfigEntry) -> bool:
    """Unload an organization."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: SolidPingConfigEntry) -> None:
    """Pause the heartbeat check, which would otherwise alert."""
    uid = entry.data.get(CONF_HEARTBEAT_CHECK)
    if not uid or not entry.options.get(CONF_HEARTBEAT):
        return
    client = _client(hass, entry)
    try:
        await client.async_identify()
        await client.async_set_check_enabled(uid, False)
    except SolidPingError as err:
        _LOGGER.warning(
            "Could not pause the heartbeat check on SolidPing, pause it there: %s", err
        )
