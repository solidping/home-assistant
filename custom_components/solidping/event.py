"""Incidents, as events that automations can react to."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SolidPingConfigEntry
from .entity import SolidPingOrgEntity

PARALLEL_UPDATES = 0

OPENED = "opened"
ACKNOWLEDGED = "acknowledged"
RESOLVED = "resolved"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolidPingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the event entity."""
    async_add_entities([IncidentEvent(entry)])


class IncidentEvent(SolidPingOrgEntity, EventEntity):
    """Fires when an incident opens, is acknowledged or is resolved."""

    _attr_event_types = [OPENED, ACKNOWLEDGED, RESOLVED]

    def __init__(self, entry: SolidPingConfigEntry) -> None:
        """Initialize the entity."""
        super().__init__(entry, "incident")
        # Incidents already open at startup are not news.
        self._seen = self.coordinator.data.incidents

    @callback
    def _handle_coordinator_update(self) -> None:
        if self.coordinator.last_update_success:
            before, now = self._seen, self.coordinator.data.incidents
            self._seen = now
            for uid, incident in before.items():
                if uid not in now:
                    self._fire(RESOLVED, incident)
            for uid, incident in now.items():
                if uid not in before:
                    self._fire(OPENED, incident)
                elif incident.get("acknowledgedAt") and not before[uid].get(
                    "acknowledgedAt"
                ):
                    self._fire(ACKNOWLEDGED, incident)
        super()._handle_coordinator_update()

    def _fire(self, event_type: str, incident: dict[str, Any]) -> None:
        check = incident.get("check") or {}
        self._trigger_event(
            event_type,
            {
                "incident_uid": incident["uid"],
                "number": incident.get("number"),
                "title": incident.get("title"),
                "kind": incident.get("kind"),
                "check_uid": incident.get("checkUid"),
                "check_name": check.get("name") or incident.get("checkName"),
                "started_at": incident.get("startedAt"),
                "reason": (incident.get("details") or {}).get("failure_reason"),
            },
        )
        # One state per event, several can come from one update.
        self.async_write_ha_state()
