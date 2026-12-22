"""Diagnostics, without credentials nor targets."""

from __future__ import annotations

from collections import Counter
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_TOKEN
from homeassistant.core import HomeAssistant

from .const import CONF_HEARTBEAT_TOKEN
from .coordinator import SolidPingConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SolidPingConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of an entry."""
    coordinator = entry.runtime_data.coordinator
    checks = coordinator.data.checks.values()
    return {
        "data": async_redact_data(entry.data, {CONF_TOKEN, CONF_HEARTBEAT_TOKEN}),
        "options": dict(entry.options),
        "last_update_success": coordinator.last_update_success,
        "poll_interval": str(coordinator.update_interval),
        "checks_by_type": dict(Counter(c.get("type") for c in checks)),
        "checks_by_status": dict(Counter(c.get("status") for c in checks)),
        "open_incidents": len(coordinator.data.incidents),
    }
