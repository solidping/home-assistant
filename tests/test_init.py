"""Entities, live updates and heartbeat."""

import asyncio
from collections.abc import Callable
from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from custom_components.solidping.const import (
    CONF_HEARTBEAT,
    CONF_HEARTBEAT_CHECK,
    DOMAIN,
    POLL_INTERVAL_FALLBACK,
    POLL_INTERVAL_LIVE,
)
from custom_components.solidping.diagnostics import async_get_config_entry_diagnostics

from .conftest import TOKEN, FakeSolidPing, make_check


async def eventually(hass: HomeAssistant, condition: Callable[[], bool]) -> None:
    """Wait for something the server or the websocket triggers."""
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)
            await hass.async_block_till_done()


def state(hass: HomeAssistant, entity_id: str) -> str | None:
    """Return a state, None without entity."""
    found = hass.states.get(entity_id)
    return found.state if found else None


async def test_entities(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """Each check has its entities, and the organization its own."""
    assert state(hass, "binary_sensor.api") == "on"
    assert state(hass, "sensor.api_status") == "up"
    assert state(hass, "sensor.api_response_time") == "42.5"
    assert state(hass, "switch.api_monitoring") == "on"
    assert state(hass, "sensor.acme_checks_down") == "0"
    assert state(hass, "sensor.acme_open_incidents") == "0"
    assert state(hass, "sensor.api_uptime_7_days") is None  # disabled by default
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await eventually(hass, lambda: state(hass, "sensor.api_uptime_30_days") == "99.5")


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("up", "on"),
        ("warning", "on"),
        ("degraded", "on"),
        ("validating", "on"),
        ("down", "off"),
        ("stale", "unknown"),
        ("created", "unknown"),
    ],
)
async def test_statuses(
    hass: HomeAssistant,
    server: FakeSolidPing,
    entry: MockConfigEntry,
    status: str,
    expected: str,
) -> None:
    """Only a confirmed outage turns the binary sensor off."""
    server.checks = {"api": make_check("api", status)}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor.api") == expected
    assert state(hass, "sensor.api_status") == status


async def test_live_status_change_and_incident(
    hass: HomeAssistant, server: FakeSolidPing, loaded: MockConfigEntry
) -> None:
    """A hint of the websocket is enough, without waiting for a poll."""
    assert loaded.runtime_data.coordinator.update_interval == POLL_INTERVAL_LIVE
    server.checks["api"]["status"] = "down"
    server.incidents["inc"] = {
        "uid": "inc",
        "number": 7,
        "title": "Api is down",
        "checkUid": "api",
        "check": {"name": "Api"},
        "details": {"failure_reason": "connection refused"},
    }
    await server.push("checks", "checks")
    await server.push("incidents", "incidents")
    await eventually(hass, lambda: state(hass, "binary_sensor.api") == "off")
    assert state(hass, "sensor.acme_checks_down") == "1"
    assert state(hass, "sensor.acme_open_incidents") == "1"

    event = hass.states.get("event.acme_incident")
    assert event.attributes["event_type"] == "opened"
    assert event.attributes["check_name"] == "Api"
    assert event.attributes["reason"] == "connection refused"

    def event_type() -> str:
        return hass.states.get("event.acme_incident").attributes["event_type"]

    server.incidents["inc"]["acknowledgedAt"] = "2026-01-01T00:00:00Z"
    await loaded.runtime_data.coordinator.async_refresh()
    assert event_type() == "acknowledged"
    server.incidents.clear()
    await loaded.runtime_data.coordinator.async_refresh()
    assert event_type() == "resolved"


async def test_subscriptions(server: FakeSolidPing, loaded: MockConfigEntry) -> None:
    """The kinds of check changes are asked for by name."""
    assert server.subscriptions == [
        {
            "type": "subscribe",
            "entity": "checks",
            "kinds": [
                "created",
                "updated",
                "deleted",
                "status_changed",
                "result_added",
            ],
        },
        {"type": "subscribe", "entity": "incidents"},
    ]


@pytest.mark.parametrize("kind", ["result_added", "results"])
async def test_result_hints_are_grouped(
    hass: HomeAssistant, server: FakeSolidPing, loaded: MockConfigEntry, kind: str
) -> None:
    """A stream of plain results costs one refresh per delay."""
    before = server.requests.count("GET /api/v1/orgs/acme/checks")
    server.checks["api"]["lastResult"]["durationMs"] = 80
    for _ in range(5):
        await server.push("checks", kind)
    await asyncio.sleep(0.2)
    assert server.requests.count("GET /api/v1/orgs/acme/checks") == before
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await eventually(hass, lambda: state(hass, "sensor.api_response_time") == "80")
    assert server.requests.count("GET /api/v1/orgs/acme/checks") == before + 1


async def test_checks_come_and_go(
    hass: HomeAssistant, server: FakeSolidPing, loaded: MockConfigEntry
) -> None:
    """Created and deleted checks are followed without a reload."""
    del server.checks["web"]
    server.checks["new"] = make_check("new", "down")
    await loaded.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor.new") == "off"
    assert state(hass, "binary_sensor.web") is None
    devices = dr.async_get(hass)
    assert (
        devices.async_get_device_by_identifier((DOMAIN, "web"), loaded.entry_id) is None
    )
    assert (
        devices.async_get_device_by_identifier((DOMAIN, "new"), loaded.entry_id)
        is not None
    )


async def test_reads_every_page(
    hass: HomeAssistant, server: FakeSolidPing, entry: MockConfigEntry
) -> None:
    """Lists longer than a page are read in full."""
    server.checks = {f"c{i}": make_check(f"c{i}") for i in range(230)}
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert len(entry.runtime_data.coordinator.data.checks) == 230


async def test_polls_without_live_updates(
    hass: HomeAssistant, server: FakeSolidPing, entry: MockConfigEntry
) -> None:
    """A server with the websocket turned off is polled."""
    server.realtime = False
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinator
    assert coordinator.update_interval == POLL_INTERVAL_FALLBACK
    server.checks["api"]["status"] = "down"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=62))
    await eventually(hass, lambda: state(hass, "binary_sensor.api") == "off")


async def test_reconnects_after_an_organization_rename(
    hass: HomeAssistant,
    server: FakeSolidPing,
    loaded: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dropped connection comes back, on the current slug."""
    server.slug = "renamed"
    server.subscribed.clear()
    await server.sockets[0].close()
    await asyncio.wait_for(server.subscribed.wait(), 10)
    await eventually(hass, lambda: loaded.runtime_data.coordinator.last_update_success)
    assert loaded.runtime_data.client.org == "renamed"


async def test_revoked_token_starts_reauth(
    hass: HomeAssistant, server: FakeSolidPing, loaded: MockConfigEntry
) -> None:
    """Home Assistant asks for a new token."""
    server.token = "pat_other"
    await loaded.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]
    assert state(hass, "binary_sensor.api") == "unavailable"


async def test_heartbeat(
    hass: HomeAssistant, server: FakeSolidPing, entry: MockConfigEntry
) -> None:
    """The heartbeat check is created once, pinged, and paused on removal."""
    hass.config_entries.async_update_entry(entry, options={CONF_HEARTBEAT: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    uid = entry.data[CONF_HEARTBEAT_CHECK]
    assert server.checks[uid]["name"] == "Home Assistant (test home)"
    assert server.beats == [uid]
    assert uid not in entry.runtime_data.coordinator.data.checks

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await eventually(hass, lambda: len(server.beats) == 2)

    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.data[CONF_HEARTBEAT_CHECK] == uid
    assert len(server.beats) == 3

    # Deleted on SolidPing: a new one is created.
    del server.checks[uid]
    server.checks["other"] = make_check("other")
    server.checks["another"] = make_check("another")
    assert await hass.config_entries.async_reload(entry.entry_id)
    uid = entry.data[CONF_HEARTBEAT_CHECK]
    assert server.beats[-1] == uid

    await hass.config_entries.async_remove(entry.entry_id)
    assert server.checks[uid]["enabled"] is False


async def test_heartbeat_turned_off(
    hass: HomeAssistant, server: FakeSolidPing, entry: MockConfigEntry
) -> None:
    """Turning the option off pauses the check, so that it does not alert."""
    hass.config_entries.async_update_entry(entry, options={CONF_HEARTBEAT: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    uid = entry.data[CONF_HEARTBEAT_CHECK]
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        flow["flow_id"], {CONF_HEARTBEAT: False}
    )
    await hass.async_block_till_done()
    assert server.checks[uid]["enabled"] is False
    assert entry.state is ConfigEntryState.LOADED


async def test_unload(
    hass: HomeAssistant, server: FakeSolidPing, loaded: MockConfigEntry
) -> None:
    """Unloading closes the websocket."""
    assert await hass.config_entries.async_unload(loaded.entry_id)
    await eventually(hass, lambda: server.sockets[0].closed)


async def test_diagnostics_hide_the_token(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Diagnostics can be pasted in an issue."""
    diagnostics = await async_get_config_entry_diagnostics(hass, loaded)
    assert TOKEN not in str(diagnostics)
    assert diagnostics["checks_by_status"] == {"up": 2}
