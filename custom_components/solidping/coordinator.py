"""Data of an organization, kept fresh by SolidPing's live updates."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    SolidPingAuthError,
    SolidPingClient,
    SolidPingError,
    SolidPingNotFoundError,
)
from .const import (
    CHECK_KINDS,
    CONF_HEARTBEAT_CHECK,
    DOMAIN,
    POLL_INTERVAL_FALLBACK,
    POLL_INTERVAL_LIVE,
    RESULT_ONLY,
    RESULTS_REFRESH_DELAY,
    UPTIME_INTERVAL,
    UPTIME_PERIODS,
    WS_RETRY_MAX,
    WS_RETRY_MIN,
)

_LOGGER = logging.getLogger(__name__)

type SolidPingConfigEntry = ConfigEntry[SolidPingRuntimeData]


@dataclass
class SolidPingRuntimeData:
    """What a loaded config entry holds."""

    client: SolidPingClient
    org: dict[str, Any]
    org_device_id: str
    coordinator: SolidPingCoordinator
    uptime: SolidPingUptimeCoordinator


@dataclass
class SolidPingData:
    """The checks and the open incidents, by uid."""

    checks: dict[str, dict[str, Any]]
    incidents: dict[str, dict[str, Any]]


class SolidPingCoordinator(DataUpdateCoordinator[SolidPingData]):
    """Reads the checks and the incidents when SolidPing says they changed."""

    config_entry: SolidPingConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: SolidPingConfigEntry, client: SolidPingClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=POLL_INTERVAL_FALLBACK,
            request_refresh_debouncer=Debouncer(
                hass, _LOGGER, cooldown=1.0, immediate=True
            ),
        )
        self.client = client
        self._cancel_results_refresh: CALLBACK_TYPE | None = None

    async def _async_update_data(self) -> SolidPingData:
        try:
            checks, incidents = await asyncio.gather(
                self.client.async_get_checks(),
                self.client.async_get_active_incidents(),
            )
        except SolidPingAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SolidPingError as err:
            raise UpdateFailed(str(err)) from err

        # Home Assistant's own heartbeat would always read "up" from here.
        own = self.config_entry.data.get(CONF_HEARTBEAT_CHECK)
        return SolidPingData(
            checks={c["uid"]: c for c in checks if c["uid"] != own},
            incidents={i["uid"]: i for i in incidents},
        )

    async def async_listen(self) -> None:
        """Follow the live updates until cancelled, reconnecting as needed."""
        delay = WS_RETRY_MIN
        try:
            while True:
                connected = False
                try:
                    # The websocket does not follow a renamed organization.
                    await self.client.async_identify()
                    socket = await self.client.async_connect_events()
                    try:
                        connected = await self._async_read(socket)
                    finally:
                        await socket.close()
                    _LOGGER.debug("Live updates closed (code %s)", socket.close_code)
                except SolidPingError as err:
                    # An invalid token starts the reauthentication from the
                    # refresh below.
                    _LOGGER.debug("Live updates unavailable: %s", err)

                self.update_interval = POLL_INTERVAL_FALLBACK
                await self.async_request_refresh()
                delay = WS_RETRY_MIN if connected else min(delay * 2, WS_RETRY_MAX)
                await asyncio.sleep(delay)
        finally:
            self._async_cancel_results_refresh()

    async def _async_read(self, socket: aiohttp.ClientWebSocketResponse) -> bool:
        """Handle the messages of a connection. Tell whether it was accepted."""
        connected = False
        async for msg in socket:
            if msg.type is not aiohttp.WSMsgType.TEXT:
                continue
            try:
                message = msg.json()
            except ValueError:
                continue
            match message.get("type"):
                case "hello":
                    connected = True
                    await socket.send_json(
                        {"type": "subscribe", "entity": "checks", "kinds": CHECK_KINDS}
                    )
                    await socket.send_json({"type": "subscribe", "entity": "incidents"})
                    self.update_interval = POLL_INTERVAL_LIVE
                    # What changed while disconnected is not replayed.
                    await self.async_request_refresh()
                case "update" if message.get("kinds") in RESULT_ONLY:
                    self._async_schedule_results_refresh()
                case "update" | "resync":
                    self._async_cancel_results_refresh()
                    await self.async_request_refresh()
                case "error":
                    _LOGGER.warning("SolidPing refused a message: %s", message)
        return connected

    @callback
    def _async_schedule_results_refresh(self) -> None:
        if self._cancel_results_refresh:
            return

        async def _refresh(_now: Any) -> None:
            self._cancel_results_refresh = None
            await self.async_request_refresh()

        self._cancel_results_refresh = async_call_later(
            self.hass, RESULTS_REFRESH_DELAY, _refresh
        )

    @callback
    def _async_cancel_results_refresh(self) -> None:
        if self._cancel_results_refresh:
            self._cancel_results_refresh()
            self._cancel_results_refresh = None


class SolidPingUptimeCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Reads the uptime of the checks that have an enabled uptime sensor.

    One request per check, hence the slow pace and the filter.
    """

    config_entry: SolidPingConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: SolidPingConfigEntry, client: SolidPingClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_uptime",
            update_interval=UPTIME_INTERVAL,
            request_refresh_debouncer=Debouncer(
                hass, _LOGGER, cooldown=5.0, immediate=False
            ),
        )
        self.client = client
        self.data = {}

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        limit = asyncio.Semaphore(4)

        async def _read(uid: str) -> tuple[str, dict[str, Any]]:
            async with limit:
                try:
                    return uid, await self.client.async_get_uptime(uid, UPTIME_PERIODS)
                except SolidPingNotFoundError:
                    return uid, {}  # deleted since the last list

        try:
            return dict(
                await asyncio.gather(*(_read(u) for u in set(self.async_contexts())))
            )
        except SolidPingAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SolidPingError as err:
            raise UpdateFailed(str(err)) from err
