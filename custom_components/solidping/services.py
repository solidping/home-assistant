"""Actions: start and end a maintenance window."""

from __future__ import annotations

from datetime import timedelta

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_CONFIG_ENTRY_ID, ATTR_DEVICE_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.util import dt as dt_util

from .api import SolidPingError
from .const import DOMAIN
from .coordinator import SolidPingConfigEntry

SERVICE_START_MAINTENANCE = "start_maintenance"
SERVICE_END_MAINTENANCE = "end_maintenance"

ATTR_DURATION = "duration"
ATTR_TITLE = "title"
ATTR_DESCRIPTION = "description"
ATTR_MAINTENANCE_UID = "maintenance_uid"

START_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DEVICE_ID): vol.All(
            cv.ensure_list, [cv.string], vol.Length(min=1)
        ),
        vol.Required(ATTR_DURATION): vol.All(
            cv.positive_time_period, vol.Range(min=timedelta(minutes=1))
        ),
        vol.Optional(ATTR_TITLE, default="Maintenance from Home Assistant"): cv.string,
        vol.Optional(ATTR_DESCRIPTION): cv.string,
    }
)

END_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_MAINTENANCE_UID): cv.string,
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
    }
)


def _failed(err: SolidPingError) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="request_failed",
        translation_placeholders={"error": str(err)},
    )


def _loaded_entries(hass: HomeAssistant) -> dict[str, SolidPingConfigEntry]:
    return {
        entry.entry_id: entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    }


def _resolve_devices(
    hass: HomeAssistant, device_ids: list[str]
) -> tuple[SolidPingConfigEntry, list[str]]:
    """Return the entry and the checks behind devices, no check meaning all."""
    entries = _loaded_entries(hass)
    devices = dr.async_get(hass)
    found: dict[str, SolidPingConfigEntry] = {}
    uids: set[str] = set()
    for device_id in device_ids:
        device = devices.async_get(device_id)
        entry = entries.get(device.config_entry_id) if device else None
        if device is None or entry is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_a_check"
            )
        found[entry.entry_id] = entry
        uids.update(uid for domain, uid in device.identifiers if domain == DOMAIN)

    if len(found) > 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="several_organizations"
        )
    entry = next(iter(found.values()))
    if entry.runtime_data.org["uid"] in uids:
        return entry, []
    return entry, sorted(uids)


async def _async_start(call: ServiceCall) -> ServiceResponse:
    entry, uids = _resolve_devices(call.hass, call.data[ATTR_DEVICE_ID])
    start = dt_util.utcnow()
    end = start + call.data[ATTR_DURATION]
    try:
        window = await entry.runtime_data.client.async_start_maintenance(
            call.data[ATTR_TITLE],
            start.isoformat(),
            end.isoformat(),
            uids,
            call.data.get(ATTR_DESCRIPTION),
        )
    except SolidPingError as err:
        raise _failed(err) from err
    return {ATTR_MAINTENANCE_UID: window["uid"], "end": end.isoformat()}


async def _async_end(call: ServiceCall) -> None:
    entries = _loaded_entries(call.hass)
    if entry_id := call.data.get(ATTR_CONFIG_ENTRY_ID):
        entries = {k: v for k, v in entries.items() if k == entry_id}
    if len(entries) != 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="choose_organization"
        )
    entry = next(iter(entries.values()))
    try:
        await entry.runtime_data.client.async_end_maintenance(
            call.data[ATTR_MAINTENANCE_UID], dt_util.utcnow().isoformat()
        )
    except SolidPingError as err:
        raise _failed(err) from err


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_START_MAINTENANCE,
        _async_start,
        schema=START_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_END_MAINTENANCE, _async_end, schema=END_SCHEMA
    )
