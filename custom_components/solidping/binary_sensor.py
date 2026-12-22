"""Whether each check is up."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SolidPingConfigEntry
from .entity import SolidPingCheckEntity, async_add_check_entities

PARALLEL_UPDATES = 0

# "validating" is a failure SolidPing has not confirmed yet: still up. The
# other statuses (created, stale, unknown) say nothing about the target.
UP_BY_STATUS = {
    "up": True,
    "warning": True,
    "degraded": True,
    "validating": True,
    "down": False,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolidPingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    async_add_check_entities(
        entry, async_add_entities, lambda uid: [CheckUpBinarySensor(entry, uid)]
    )


class CheckUpBinarySensor(SolidPingCheckEntity, BinarySensorEntity):
    """On while the check is up."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_name = None

    def __init__(self, entry: SolidPingConfigEntry, uid: str) -> None:
        """Initialize the entity."""
        super().__init__(entry, uid, "up")

    @property
    def is_on(self) -> bool | None:
        """Return whether the check is up, None when paused or without data."""
        if not self.check.get("enabled"):
            return None
        return UP_BY_STATUS.get(self.check.get("status", ""))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return what identifies the check in a template."""
        return {
            "check_uid": self._uid,
            "slug": self.check.get("slug"),
            "type": self.check.get("type"),
            "target": self.check.get("targetHost"),
            "labels": self.check.get("labels") or {},
        }
