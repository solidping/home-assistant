"""Config flow."""

import asyncio

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.config_entry_oauth2_flow import (
    AUTH_CALLBACK_PATH,
    MY_AUTH_CALLBACK_PATH,
)
from homeassistant.setup import async_setup_component

from custom_components.solidping.api import browser_url, normalize_url
from custom_components.solidping.const import CONF_HEARTBEAT, DOMAIN

from .conftest import TOKEN, FakeSolidPing


async def submit(hass: HomeAssistant, url: str, token: str = TOKEN) -> dict:
    """Fill in the first form."""
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {
            CONF_URL: url,
            CONF_VERIFY_SSL: True,
            CONF_HEARTBEAT: False,
            **({CONF_TOKEN: token} if token else {}),
        },
    )


async def test_create(hass: HomeAssistant, server: FakeSolidPing) -> None:
    """The organization comes from the token."""
    result = await submit(hass, f"{server.url}/d/orgs/acme/checks", f" {TOKEN} ")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Acme"
    assert result["data"] == {
        CONF_URL: server.url,
        CONF_TOKEN: TOKEN,
        CONF_VERIFY_SSL: True,
    }
    await hass.async_block_till_done()
    assert (await submit(hass, server.url))["reason"] == "already_configured"


async def test_errors(hass: HomeAssistant, server: FakeSolidPing) -> None:
    """Each mistake shows on its field."""
    assert (await submit(hass, server.url, "pat_x"))["errors"] == {
        CONF_TOKEN: "invalid_auth"
    }
    server.forbidden = True
    assert (await submit(hass, server.url))["errors"] == {CONF_TOKEN: "forbidden"}
    assert (await submit(hass, "http://127.0.0.1:1"))["errors"] == {
        "base": "cannot_connect"
    }
    assert (await submit(hass, "ftp://acme.com"))["errors"] == {CONF_URL: "invalid_url"}


async def answered(hass: HomeAssistant, flow_id: str) -> dict:
    """Let the user answer in SolidPing, then the browser go on."""
    await hass.config_entries.flow._progress[flow_id]._approval_task
    return await hass.config_entries.flow.async_configure(flow_id)


@pytest.mark.parametrize(
    ("answer", "errors"),
    [
        ("code=good", None),
        ("code=late", {"base": "approval_expired"}),
        ("error=access_denied", {"base": "approval_denied"}),
    ],
)
async def test_redirect(
    hass: HomeAssistant,
    server: FakeSolidPing,
    hass_client_no_auth: ClientSessionGenerator,
    answer: str,
    errors: dict | None,
) -> None:
    """SolidPing sends the browser back, through My Home Assistant."""
    assert await async_setup_component(hass, "auth", {})
    hass.config.components.add("my")
    server.redirects = "yes"
    result = await submit(hass, server.url, "")
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    assert result["step_id"] == "approve"
    assert server.redirect["redirectUri"] == MY_AUTH_CALLBACK_PATH
    browser = await hass_client_no_auth()
    state = server.redirect["state"]
    resp = await browser.get(f"{AUTH_CALLBACK_PATH}?state={state}&{answer}")
    assert resp.status == 200
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    if errors:
        assert result["errors"] == errors
        return
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_TOKEN] == TOKEN
    await hass.async_block_till_done()


@pytest.mark.parametrize("redirects", ["refused", "ignored"])
async def test_approve_on_older_servers(
    hass: HomeAssistant, server: FakeSolidPing, redirects: str
) -> None:
    """A server without the redirect is polled."""
    hass.config.components.add("my")
    server.redirects = redirects
    result = await submit(hass, server.url, "")
    assert result["step_id"] == "approve_code"
    result = await answered(hass, result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_approve(hass: HomeAssistant, server: FakeSolidPing) -> None:
    """Without a token, SolidPing gives one once the user has approved."""
    result = await submit(hass, server.url, "")
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    assert result["url"] == f"{server.url}/d/device?user_code=WDJP-4KXR"
    assert result["description_placeholders"] == {"code": "WDJP-4KXR"}
    result = await answered(hass, result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_URL: server.url,
        CONF_TOKEN: TOKEN,
        CONF_VERIFY_SSL: True,
    }
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("code", "error"),
    [("access_denied", "approval_denied"), ("expired_token", "approval_expired")],
)
async def test_not_approved(
    hass: HomeAssistant, server: FakeSolidPing, code: str, error: str
) -> None:
    """The form comes back, and submitting it asks again."""
    server.approval = [code, ""]
    result = await answered(hass, (await submit(hass, server.url, ""))["flow_id"])
    assert result["errors"] == {"base": error}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: server.url, CONF_VERIFY_SSL: True, CONF_HEARTBEAT: False},
    )
    result = await answered(hass, result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_closed_dialog(hass: HomeAssistant, server: FakeSolidPing) -> None:
    """Closing the dialog stops the polling."""
    server.approval = ["authorization_pending"] * 1000
    result = await submit(hass, server.url, "")
    task = hass.config_entries.flow._progress[result["flow_id"]]._approval_task
    hass.config_entries.flow.async_abort(result["flow_id"])
    await asyncio.wait([task], timeout=5)
    assert task.cancelled()


async def test_approval_not_available(
    hass: HomeAssistant, server: FakeSolidPing
) -> None:
    """An older server needs a token."""
    server.approvals = False
    assert (await submit(hass, server.url, ""))["errors"] == {
        CONF_TOKEN: "token_needed"
    }


async def test_reauth_approved(
    hass: HomeAssistant, server: FakeSolidPing, loaded: MockConfigEntry
) -> None:
    """An expired access is renewed the same way."""
    server.token = "pat_new"
    flow = await loaded.start_reauth_flow(hass)
    await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    result = await answered(hass, flow["flow_id"])
    assert result["reason"] == "reauth_successful"
    assert loaded.data[CONF_TOKEN] == "pat_new"
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("base", "link", "expected"),
    [
        ("http://solidping:4000", "https://acme.com/d/device", None),
        ("http://localhost:4000", "http://localhost:4000/d/device", None),
        (
            "http://nas.local:4000",
            "http://localhost:4000/d/device?user_code=A",
            "http://nas.local:4000/d/device?user_code=A",
        ),
        ("https://acme.com", "javascript:alert(1)", "https://acme.com/alert(1)"),
    ],
)
def test_browser_url(base: str, link: str, expected: str | None) -> None:
    """The server knows its public address, unless nobody told it."""
    assert browser_url(base, link) == (expected or link)


async def test_reauth(
    hass: HomeAssistant, server: FakeSolidPing, loaded: MockConfigEntry
) -> None:
    """A new token replaces the old one."""
    server.token = "pat_new"
    flow = await loaded.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_TOKEN: "pat_new"}
    )
    assert result["reason"] == "reauth_successful"
    assert loaded.data[CONF_TOKEN] == "pat_new"
    await hass.async_block_till_done()


async def test_reconfigure_refuses_another_organization(
    hass: HomeAssistant, server: FakeSolidPing, entry: MockConfigEntry
) -> None:
    """Entities belong to an organization, so the entry must keep it."""
    hass.config_entries.async_update_entry(entry, unique_id="org-other")
    flow = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {CONF_URL: server.url, CONF_TOKEN: TOKEN, CONF_VERIFY_SSL: True},
    )
    assert result["reason"] == "wrong_organization"


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("solidping.io", "https://solidping.io"),
        (" http://nas.local:4000/d/ ", "http://nas.local:4000"),
        ("https://solidping.io/", "https://solidping.io"),
    ],
)
def test_normalize_url(given: str, expected: str) -> None:
    """Whatever page is pasted, the origin is kept."""
    assert normalize_url(given) == expected


@pytest.mark.parametrize("given", ["", "ftp://acme.com", "http://", "https://a:b:c"])
def test_normalize_url_refuses(given: str) -> None:
    """Anything without an http origin is refused."""
    with pytest.raises(ValueError, match="Invalid URL"):
        normalize_url(given)
