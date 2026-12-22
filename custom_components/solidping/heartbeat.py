"""Home Assistant's own heartbeat: SolidPing alerts when it stops."""

from __future__ import annotations

from datetime import datetime
import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_interval

from .api import SolidPingClient, SolidPingError, SolidPingNotFoundError
from .const import (
    CONF_HEARTBEAT,
    CONF_HEARTBEAT_CHECK,
    CONF_HEARTBEAT_TOKEN,
    HEARTBEAT_INTERVAL,
    HEARTBEAT_PERIOD,
)
from .coordinator import SolidPingConfigEntry

_LOGGER = logging.getLogger(__name__)


async def async_setup_heartbeat(
    hass: HomeAssistant, entry: SolidPingConfigEntry, client: SolidPingClient
) -> None:
    """Bring the heartbeat check in line with the option, and start the beats.

    Never fails the setup: monitoring works without the heartbeat.
    """
    uid = entry.data.get(CONF_HEARTBEAT_CHECK)
    token = entry.data.get(CONF_HEARTBEAT_TOKEN)
    wanted = entry.options.get(CONF_HEARTBEAT, False)

    try:
        if uid:
            try:
                check = await client.async_get_check(uid)
            except SolidPingNotFoundError:
                uid = None  # deleted on SolidPing
            else:
                if bool(check.get("enabled")) != wanted:
                    await client.async_set_check_enabled(uid, wanted)
                # The token may have been rotated there.
                token = check.get("config", {}).get("token") or token
        if wanted and not uid:
            check = await client.async_create_heartbeat_check(
                f"Home Assistant ({hass.config.location_name})", HEARTBEAT_PERIOD
            )
            uid, token = check["uid"], check["config"]["token"]
        if uid:
            hass.config_entries.async_update_entry(
                entry,
                data={
                    **entry.data,
                    CONF_HEARTBEAT_CHECK: uid,
                    CONF_HEARTBEAT_TOKEN: token,
                },
            )
    except SolidPingError as err:
        _LOGGER.warning("Could not set up the heartbeat check on SolidPing: %s", err)

    if not wanted or not uid or not token:
        return

    failing = False

    async def _beat(_now: datetime | None = None) -> None:
        nonlocal failing
        try:
            await client.async_send_heartbeat(uid, token)
        except SolidPingError as err:
            if not failing:
                _LOGGER.warning("Could not send the heartbeat to SolidPing: %s", err)
            failing = True
        else:
            failing = False

    await _beat()
    entry.async_on_unload(async_track_time_interval(hass, _beat, HEARTBEAT_INTERVAL))
