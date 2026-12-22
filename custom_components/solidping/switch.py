"""Pause and resume the checks."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import SolidPingError
from .const import DOMAIN
from .coordinator import SolidPingConfigEntry
from .entity import SolidPingCheckEntity, async_add_check_entities

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolidPingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches."""
    async_add_check_entities(
        entry, async_add_entities, lambda uid: [MonitoringSwitch(entry, uid)]
    )


class MonitoringSwitch(SolidPingCheckEntity, SwitchEntity):
    """On while SolidPing runs the check, off while it is paused."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: SolidPingConfigEntry, uid: str) -> None:
        """Initialize the entity."""
        super().__init__(entry, uid, "monitoring")

    @property
    def is_on(self) -> bool:
        """Return whether the check runs."""
        return bool(self.check.get("enabled"))

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Resume the check."""
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Pause the check."""
        await self._async_set(False)

    async def _async_set(self, enabled: bool) -> None:
        try:
            await self.coordinator.client.async_set_check_enabled(self._uid, enabled)
        except SolidPingError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="request_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        await self.coordinator.async_refresh()
