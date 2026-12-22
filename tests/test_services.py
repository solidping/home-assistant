"""Pausing checks and maintenance windows."""

from datetime import datetime, timedelta

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.solidping.const import DOMAIN

from .conftest import ORG, FakeSolidPing


def device_id(hass: HomeAssistant, uid: str) -> str:
    """Return the id of the device of a check, or of the organization."""
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    return (
        dr.async_get(hass)
        .async_get_device_by_identifier((DOMAIN, uid), entry.entry_id)
        .id
    )


async def start(hass: HomeAssistant, *uids: str) -> dict[str, str]:
    """Start a ten-minute maintenance."""
    return await hass.services.async_call(
        DOMAIN,
        "start_maintenance",
        {"device_id": [device_id(hass, u) for u in uids], "duration": {"minutes": 10}},
        blocking=True,
        return_response=True,
    )


async def test_pause_and_resume(
    hass: HomeAssistant, server: FakeSolidPing, loaded: MockConfigEntry
) -> None:
    """The switch pauses the check on SolidPing."""
    target = {"entity_id": "switch.api_monitoring"}
    await hass.services.async_call("switch", "turn_off", target, blocking=True)
    assert server.checks["api"]["enabled"] is False
    assert hass.states.get("switch.api_monitoring").state == "off"
    assert hass.states.get("sensor.api_status").state == "paused"
    assert hass.states.get("binary_sensor.api").state == "unknown"
    await hass.services.async_call("switch", "turn_on", target, blocking=True)
    assert server.checks["api"]["enabled"] is True


async def test_maintenance_of_a_check(
    hass: HomeAssistant, server: FakeSolidPing, loaded: MockConfigEntry
) -> None:
    """The window covers the chosen check only, and can end early."""
    response = await start(hass, "api")
    window = server.windows[response["maintenance_uid"]]
    assert window["checks"] == ["api"]
    begin, end = (datetime.fromisoformat(window[k]) for k in ("startAt", "endAt"))
    assert end - begin == timedelta(minutes=10)

    await hass.services.async_call(
        DOMAIN,
        "end_maintenance",
        {"maintenance_uid": response["maintenance_uid"]},
        blocking=True,
    )
    assert datetime.fromisoformat(window["endAt"]) < end


async def test_maintenance_of_the_organization(
    hass: HomeAssistant, server: FakeSolidPing, loaded: MockConfigEntry
) -> None:
    """The organization's device stands for every check."""
    response = await start(hass, ORG["uid"], "api")
    assert server.windows[response["maintenance_uid"]]["checks"] == []


async def test_failed_maintenance_leaves_no_window(
    hass: HomeAssistant, server: FakeSolidPing, loaded: MockConfigEntry
) -> None:
    """A window without its checks would silence the whole organization."""
    server.fail_window_checks = True
    with pytest.raises(HomeAssistantError):
        await start(hass, "api")
    assert server.windows == {}


async def test_foreign_device(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """A device of another integration is refused."""
    other = MockConfigEntry(domain="other")
    other.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("other", "1")}
    )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "start_maintenance",
            {"device_id": device.id, "duration": 600},
            blocking=True,
        )
