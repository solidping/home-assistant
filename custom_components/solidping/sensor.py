"""Status, response time and uptime of the checks."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import UPTIME_PERIODS
from .coordinator import SolidPingConfigEntry, SolidPingUptimeCoordinator
from .entity import (
    SolidPingCheckEntity,
    SolidPingOrgEntity,
    async_add_check_entities,
    check_device_info,
)

PARALLEL_UPDATES = 0

STATUSES = [
    "up",
    "warning",
    "degraded",
    "validating",
    "down",
    "stale",
    "created",
    "paused",
]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolidPingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    async_add_entities([ChecksDownSensor(entry), OpenIncidentsSensor(entry)])

    def _entities(uid: str) -> list[Entity]:
        return [
            StatusSensor(entry, uid),
            ResponseTimeSensor(entry, uid),
            *(UptimeSensor(entry, uid, period) for period in UPTIME_PERIODS),
        ]

    async_add_check_entities(entry, async_add_entities, _entities)


class ChecksDownSensor(SolidPingOrgEntity, SensorEntity):
    """How many checks are down."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, entry: SolidPingConfigEntry) -> None:
        """Initialize the entity."""
        super().__init__(entry, "checks_down")

    @property
    def native_value(self) -> int:
        """Return the number of enabled checks that are down."""
        return sum(
            1
            for check in self.coordinator.data.checks.values()
            if check.get("enabled") and check.get("status") == "down"
        )


class OpenIncidentsSensor(SolidPingOrgEntity, SensorEntity):
    """How many incidents are open."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, entry: SolidPingConfigEntry) -> None:
        """Initialize the entity."""
        super().__init__(entry, "open_incidents")

    @property
    def native_value(self) -> int:
        """Return the number of open incidents."""
        return len(self.coordinator.data.incidents)


class StatusSensor(SolidPingCheckEntity, SensorEntity):
    """The status SolidPing shows, in full."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUSES

    def __init__(self, entry: SolidPingConfigEntry, uid: str) -> None:
        """Initialize the entity."""
        super().__init__(entry, uid, "status")

    @property
    def native_value(self) -> str | None:
        """Return the status."""
        if not self.check.get("enabled"):
            return "paused"
        status = self.check.get("status")
        return status if status in STATUSES else None


class ResponseTimeSensor(SolidPingCheckEntity, SensorEntity):
    """The response time of the last probe."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, entry: SolidPingConfigEntry, uid: str) -> None:
        """Initialize the entity."""
        super().__init__(entry, uid, "response_time")

    @property
    def native_value(self) -> float | None:
        """Return the response time, None unless the last probe succeeded."""
        result = self.check.get("lastResult") or {}
        if not self.check.get("enabled") or result.get("status") not in (
            "up",
            "warning",
        ):
            return None
        return result.get("durationMs")


class UptimeSensor(CoordinatorEntity[SolidPingUptimeCoordinator], SensorEntity):
    """The share of successful probes over a period."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(self, entry: SolidPingConfigEntry, uid: str, period: str) -> None:
        """Initialize the entity."""
        super().__init__(entry.runtime_data.uptime, context=uid)
        self._uid = uid
        self._period = period
        self._attr_translation_key = f"uptime_{period}"
        self._attr_unique_id = f"{uid}_uptime_{period}"
        self._attr_entity_registry_enabled_default = period == "30d"
        self._attr_device_info = check_device_info(
            entry, entry.runtime_data.coordinator.data.checks[uid]
        )

    async def async_added_to_hass(self) -> None:
        """Ask for the uptime of this check, not read until now."""
        await super().async_added_to_hass()
        if self._uid not in self.coordinator.data:
            await self.coordinator.async_request_refresh()

    @property
    def native_value(self) -> float | None:
        """Return the uptime, None when nothing was measured."""
        return self.coordinator.data.get(self._uid, {}).get(self._period)
