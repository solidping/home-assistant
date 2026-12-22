"""Config flow."""

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.solidping.api import normalize_url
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
            CONF_TOKEN: token,
            CONF_VERIFY_SSL: True,
            CONF_HEARTBEAT: False,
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
