"""Config flow: a server and an API token."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    SolidPingAuthError,
    SolidPingClient,
    SolidPingError,
    SolidPingForbiddenError,
    normalize_url,
)
from .const import CONF_HEARTBEAT, DEFAULT_URL, DOMAIN
from .coordinator import SolidPingConfigEntry

_TOKEN = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_SERVER: dict[Any, Any] = {
    vol.Required(CONF_URL, default=DEFAULT_URL): TextSelector(
        TextSelectorConfig(type=TextSelectorType.URL)
    ),
    vol.Required(CONF_TOKEN): _TOKEN,
    vol.Required(CONF_VERIFY_SSL, default=True): bool,
}
USER_SCHEMA = vol.Schema({**_SERVER, vol.Required(CONF_HEARTBEAT, default=True): bool})
RECONFIGURE_SCHEMA = vol.Schema(_SERVER)
REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_TOKEN): _TOKEN})
OPTIONS_SCHEMA = vol.Schema({vol.Required(CONF_HEARTBEAT, default=False): bool})


class SolidPingConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the config flow."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: SolidPingConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return OptionsFlow()

    async def _async_validate(
        self, server: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
        """Return the entry data, the organization and the form errors."""
        try:
            url = normalize_url(server[CONF_URL])
        except ValueError:
            return {}, {}, {CONF_URL: "invalid_url"}
        data = {
            CONF_URL: url,
            CONF_TOKEN: server[CONF_TOKEN].strip(),
            CONF_VERIFY_SSL: server[CONF_VERIFY_SSL],
        }
        client = SolidPingClient(
            async_get_clientsession(self.hass, verify_ssl=data[CONF_VERIFY_SSL]),
            url,
            data[CONF_TOKEN],
        )
        try:
            org = await client.async_identify()
            # Tokens limited to MCP or to evidence stop here.
            await client.async_get_active_incidents()
        except SolidPingAuthError:
            return {}, {}, {CONF_TOKEN: "invalid_auth"}
        except SolidPingForbiddenError:
            return {}, {}, {CONF_TOKEN: "forbidden"}
        except SolidPingError:
            return {}, {}, {"base": "cannot_connect"}
        return data, org, {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the server and the token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data, org, errors = await self._async_validate(user_input)
            if not errors:
                await self.async_set_unique_id(org["uid"])
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=org.get("name") or org["slug"],
                    data=data,
                    options={CONF_HEARTBEAT: user_input[CONF_HEARTBEAT]},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the server address or the token."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data, org, errors = await self._async_validate(user_input)
            if not errors:
                await self.async_set_unique_id(org["uid"])
                self._abort_if_unique_id_mismatch(reason="wrong_organization")
                return self.async_update_reload_and_abort(entry, data_updates=data)
        shown = user_input or {k: v for k, v in entry.data.items() if k != CONF_TOKEN}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(RECONFIGURE_SCHEMA, shown),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a token that stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new token."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data, org, errors = await self._async_validate({**entry.data, **user_input})
            if not errors:
                await self.async_set_unique_id(org["uid"])
                self._abort_if_unique_id_mismatch(reason="wrong_organization")
                return self.async_update_reload_and_abort(entry, data_updates=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={"organization": entry.title},
        )


class OptionsFlow(OptionsFlowWithReload):
    """Turn the heartbeat on or off."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, self.config_entry.options
            ),
        )
