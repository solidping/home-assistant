"""Base entities."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.const import CONF_URL
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SolidPingConfigEntry, SolidPingCoordinator


def check_device_info(entry: SolidPingConfigEntry, check: dict[str, Any]) -> DeviceInfo:
    """Return the device of a check."""
    org = entry.runtime_data.org
    return DeviceInfo(
        identifiers={(DOMAIN, check["uid"])},
        name=check.get("name") or check.get("slug") or check["uid"],
        manufacturer="SolidPing",
        model=f"{check['type']} check",
        entry_type=DeviceEntryType.SERVICE,
        via_device_id=entry.runtime_data.org_device_id,
        configuration_url=(
            f"{entry.data[CONF_URL]}/d/orgs/{org['slug']}/checks/{check['uid']}"
        ),
    )


@callback
def async_add_check_entities(
    entry: SolidPingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factory: Callable[[str], Iterable[Entity]],
) -> None:
    """Add the entities of every check, now and when a check is created."""
    coordinator = entry.runtime_data.coordinator
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        current = set(coordinator.data.checks)
        new = current - known
        known.intersection_update(current)
        known.update(new)
        if new:
            async_add_entities(entity for uid in new for entity in factory(uid))

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class SolidPingOrgEntity(CoordinatorEntity[SolidPingCoordinator]):
    """An entity of the organization."""

    _attr_has_entity_name = True

    def __init__(self, entry: SolidPingConfigEntry, key: str) -> None:
        """Initialize the entity."""
        super().__init__(entry.runtime_data.coordinator)
        org_uid = entry.runtime_data.org["uid"]
        self._attr_translation_key = key
        self._attr_unique_id = f"{org_uid}_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, org_uid)})


class SolidPingCheckEntity(CoordinatorEntity[SolidPingCoordinator]):
    """An entity of a check."""

    _attr_has_entity_name = True

    def __init__(self, entry: SolidPingConfigEntry, uid: str, key: str) -> None:
        """Initialize the entity."""
        super().__init__(entry.runtime_data.coordinator, context=uid)
        self._uid = uid
        self._attr_translation_key = key
        self._attr_unique_id = f"{uid}_{key}"
        self._attr_device_info = check_device_info(entry, self.check)

    @property
    def check(self) -> dict[str, Any]:
        """Return the check as last read."""
        return self.coordinator.data.checks[self._uid]

    @property
    def available(self) -> bool:
        """Return whether the check is known."""
        return super().available and self._uid in self.coordinator.data.checks

    @callback
    def _handle_coordinator_update(self) -> None:
        # A deleted check has no state to write: its device is being removed.
        if self._uid in self.coordinator.data.checks:
            super()._handle_coordinator_update()
