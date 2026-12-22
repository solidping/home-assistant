"""Config flow: a server, and an access that the user approves there."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from yarl import URL

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_USER,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.config_entry_oauth2_flow import (
    LocalOAuth2ImplementationWithPkce,
)
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    Approval,
    SolidPingApprovalError,
    SolidPingAuthError,
    SolidPingClient,
    SolidPingError,
    SolidPingForbiddenError,
    SolidPingNotFoundError,
    normalize_url,
)
from .const import CONF_HEARTBEAT, DEFAULT_URL, DOMAIN
from .coordinator import SolidPingConfigEntry

CLIENT_ID = "home-assistant"
CLIENT_NAME = "Home Assistant"

_TOKEN = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_URL = {
    vol.Required(CONF_URL, default=DEFAULT_URL): TextSelector(
        TextSelectorConfig(type=TextSelectorType.URL)
    )
}
_ACCESS = {
    vol.Required(CONF_VERIFY_SSL, default=True): bool,
    vol.Optional(CONF_TOKEN): _TOKEN,
}
USER_SCHEMA = vol.Schema(
    {**_URL, vol.Required(CONF_HEARTBEAT, default=True): bool, **_ACCESS}
)
RECONFIGURE_SCHEMA = vol.Schema({**_URL, **_ACCESS})
REAUTH_SCHEMA = vol.Schema({vol.Optional(CONF_TOKEN): _TOKEN})
OPTIONS_SCHEMA = vol.Schema({vol.Required(CONF_HEARTBEAT, default=False): bool})


class SolidPingConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the config flow."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: SolidPingConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return OptionsFlow()

    def __init__(self) -> None:
        """Initialize the flow."""
        self._input: dict[str, Any] = {}
        self._approval: Approval | None = None
        self._approval_task: asyncio.Task[None] | None = None
        self._approval_error = ""
        self._code = ""
        self._verifier = ""

    @callback
    def async_remove(self) -> None:
        """Stop waiting when the dialog is closed."""
        if self._approval_task:
            self._approval_task.cancel()

    def _client(self, token: str = "") -> SolidPingClient:
        return SolidPingClient(
            async_get_clientsession(self.hass, verify_ssl=self._input[CONF_VERIFY_SSL]),
            self._input[CONF_URL],
            token,
        )

    async def _async_redirect(self) -> dict[str, str] | None:
        """Return where SolidPing sends the browser once the user has answered.

        Home Assistant builds it, with the state that resumes this flow.
        """
        oauth = LocalOAuth2ImplementationWithPkce(
            self.hass, DOMAIN, CLIENT_ID, self._input[CONF_URL], ""
        )
        try:
            url = URL(await oauth.async_generate_authorize_url(self.flow_id))
        except RuntimeError:
            # Without My Home Assistant, nor the address the browser uses.
            return None
        self._verifier = oauth.code_verifier
        return {
            "clientId": CLIENT_ID,
            "redirectUri": url.query["redirect_uri"],
            "codeChallenge": url.query["code_challenge"],
            "state": url.query["state"],
        }

    async def _async_submit(self, user_input: dict[str, Any]) -> ConfigFlowResult:
        """Use the token of the form, or have one approved in SolidPing."""
        self._input = user_input
        try:
            url = normalize_url(user_input[CONF_URL])
        except ValueError:
            return self._show_form({CONF_URL: "invalid_url"})
        self._input = {**user_input, CONF_URL: url}
        if token := user_input.get(CONF_TOKEN, "").strip():
            return await self._async_use_token(token)
        try:
            self._approval = await self._client().async_request_approval(
                CLIENT_NAME, await self._async_redirect()
            )
        except SolidPingNotFoundError:
            return self._show_form({CONF_TOKEN: "token_needed"})
        except SolidPingError:
            return self._show_form({"base": "cannot_connect"})
        self._approval_error = ""
        self._code = ""
        if self._approval.redirects:
            return await self.async_step_approve()
        self._approval_task = self.hass.async_create_background_task(
            self._async_wait_for_approval(self._approval), "solidping approval"
        )
        return await self.async_step_approve_code()

    async def _async_wait_for_approval(self, approval: Approval) -> None:
        """Move the flow on once the user has answered in SolidPing."""
        try:
            self._input[CONF_TOKEN] = await self._client().async_wait_for_token(
                approval
            )
        except SolidPingApprovalError as err:
            self._approval_error = (
                "approval_denied" if err.code == "access_denied" else "approval_expired"
            )
        await self.hass.config_entries.flow.async_configure(self.flow_id, {})

    async def async_step_approve(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Send the user to SolidPing, which sends them back with a code."""
        if user_input is not None:
            self._code = user_input.get("code", "")
            if not self._code:
                self._approval_error = "approval_denied"
            return self.async_external_step_done(next_step_id="approved")
        return self.async_external_step(step_id="approve", url=self._approval.url)

    async def async_step_approve_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Send the user to SolidPing, and wait for their answer."""
        if user_input is not None:
            return self.async_external_step_done(next_step_id="approved")
        return self.async_external_step(
            step_id="approve_code",
            url=self._approval.url,
            description_placeholders={"code": self._approval.user_code},
        )

    async def async_step_approved(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Go on with the answer of the user."""
        if self._approval_error:
            return self._show_form({"base": self._approval_error})
        if self._code:
            try:
                token = await self._client().async_exchange_code(
                    self._approval, self._code, self._verifier
                )
            except SolidPingApprovalError:
                return self._show_form({"base": "approval_expired"})
            except SolidPingError:
                return self._show_form({"base": "cannot_connect"})
            return await self._async_use_token(token)
        # Not kept: if it fails, the form must not submit it again.
        return await self._async_use_token(self._input.pop(CONF_TOKEN))

    async def _async_use_token(self, token: str) -> ConfigFlowResult:
        """Check the token, then create or update the entry."""
        client = self._client(token)
        try:
            org = await client.async_identify()
            # Tokens limited to MCP or to evidence stop here.
            await client.async_get_active_incidents()
        except SolidPingAuthError:
            return self._show_form({CONF_TOKEN: "invalid_auth"})
        except SolidPingForbiddenError:
            return self._show_form({CONF_TOKEN: "forbidden"})
        except SolidPingError:
            return self._show_form({"base": "cannot_connect"})
        data = {
            CONF_URL: self._input[CONF_URL],
            CONF_TOKEN: token,
            CONF_VERIFY_SSL: self._input[CONF_VERIFY_SSL],
        }
        await self.async_set_unique_id(org["uid"])
        if self.source == SOURCE_USER:
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=org.get("name") or org["slug"],
                data=data,
                options={CONF_HEARTBEAT: self._input[CONF_HEARTBEAT]},
            )
        self._abort_if_unique_id_mismatch(reason="wrong_organization")
        entry = (
            self._get_reauth_entry()
            if self.source == SOURCE_REAUTH
            else self._get_reconfigure_entry()
        )
        return self.async_update_reload_and_abort(entry, data_updates=data)

    def _show_form(self, errors: dict[str, str] | None = None) -> ConfigFlowResult:
        """Show the form of this flow, with what was typed."""
        if self.source == SOURCE_REAUTH:
            return self.async_show_form(
                step_id="reauth_confirm",
                data_schema=REAUTH_SCHEMA,
                errors=errors,
                description_placeholders={
                    "organization": self._get_reauth_entry().title
                },
            )
        user = self.source == SOURCE_USER
        return self.async_show_form(
            step_id="user" if user else "reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA if user else RECONFIGURE_SCHEMA, self._input
            ),
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the server."""
        if user_input is None:
            return self._show_form()
        return await self._async_submit(user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the server address or the token."""
        if user_input is None:
            data = self._get_reconfigure_entry().data
            self._input = {k: v for k, v in data.items() if k != CONF_TOKEN}
            return self._show_form()
        return await self._async_submit(user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a token that stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace the token."""
        if user_input is None:
            return self._show_form()
        data = self._get_reauth_entry().data
        return await self._async_submit(
            {**data, CONF_TOKEN: user_input.get(CONF_TOKEN, "")}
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
