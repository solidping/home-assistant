"""A fake SolidPing server, websocket included, and a config entry on it."""

from __future__ import annotations

import asyncio
from base64 import urlsafe_b64encode
from collections.abc import AsyncGenerator
from hashlib import sha256
import re
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.const import CONF_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant

from custom_components.solidping.const import CONF_HEARTBEAT, DOMAIN

TOKEN = "pat_good"
ORG = {"uid": "org-1", "slug": "acme", "name": "Acme"}


@pytest.fixture(autouse=True, scope="session")
def mock_bluetooth_adapters() -> None:
    """Turn off the Bluetooth mock of the test helper.

    SolidPing does not use Bluetooth, and that mock only works with the exact
    Bluetooth packages that Home Assistant pins.
    """


def make_check(uid: str, status: str = "up", **values: Any) -> dict[str, Any]:
    """Return a check as the list endpoint renders it."""
    return {
        "uid": uid,
        "name": uid.capitalize(),
        "slug": uid,
        "type": "http",
        "targetHost": "acme.com",
        "enabled": True,
        "status": status,
        "lastResult": {"uid": "r", "status": status, "durationMs": 42.5},
        **values,
    }


class FakeSolidPing:
    """State and requests of the fake server."""

    def __init__(self) -> None:
        """Start with two checks."""
        self.url = ""
        self.token = TOKEN
        self.slug = ORG["slug"]
        self.checks = {c["uid"]: c for c in (make_check("api"), make_check("web"))}
        self.incidents: dict[str, dict[str, Any]] = {}
        self.windows: dict[str, dict[str, Any]] = {}
        self.beats: list[str] = []
        self.requests: list[str] = []
        self.sockets: list[web.WebSocketResponse] = []
        self.subscribed = asyncio.Event()
        self.subscriptions: list[dict[str, Any]] = []
        self.realtime = True
        self.fail_window_checks = False
        self.forbidden = False
        # Answers to the polls: an error code, or "" for the token.
        self.approval = ["authorization_pending", ""]
        self.approvals = True
        self.approval_link = ""
        # How the server takes a redirect: "yes", "refused" or "ignored".
        self.redirects = "refused"
        self.redirect: dict[str, str] = {}

    def app(self) -> web.Application:
        """Return the application."""

        @web.middleware
        async def guard(request: web.Request, handler: Any) -> web.StreamResponse:
            self.requests.append(f"{request.method} {request.path}")
            if not re.search("/heartbeat/|/auth/device", request.path):
                if request.headers.get("Authorization") != f"Bearer {self.token}":
                    return web.json_response({"title": "Invalid"}, status=401)
                if request.match_info.get("org", self.slug) != self.slug:
                    return web.json_response({"title": "No org"}, status=404)
            return await handler(request)

        app = web.Application(middlewares=[guard])
        org = "/api/v1/orgs/{org}"
        app.add_routes(
            [
                web.get("/api/v1/auth/me", self._me),
                web.post("/api/v1/auth/device", self._start_approval),
                web.post("/api/v1/auth/device/token", self._poll_approval),
                web.get(f"{org}/checks", self._list_checks),
                web.post(f"{org}/checks", self._create_check),
                web.get(f"{org}/checks/{{uid}}", self._get_check),
                web.patch(f"{org}/checks/{{uid}}", self._patch_check),
                web.get(f"{org}/checks/{{uid}}/availability", self._availability),
                web.get(f"{org}/incidents", self._list_incidents),
                web.post(f"{org}/maintenance-windows", self._create_window),
                web.patch(f"{org}/maintenance-windows/{{uid}}", self._patch_window),
                web.delete(f"{org}/maintenance-windows/{{uid}}", self._delete_window),
                web.put(f"{org}/maintenance-windows/{{uid}}/checks", self._set_checks),
                web.post("/api/v1/heartbeat/{org}/{uid}", self._beat),
                web.get(f"{org}/events/ws", self._events),
            ]
        )
        return app

    async def push(self, entity: str, *kinds: str) -> None:
        """Send an update hint."""
        for socket in self.sockets:
            if not socket.closed:
                await socket.send_json(
                    {"type": "update", "entity": entity, "kinds": list(kinds)}
                )

    async def _start_approval(self, request: web.Request) -> web.Response:
        if not self.approvals:
            return web.json_response({"title": "Not found"}, status=404)
        body = await request.json()
        assert body.pop("clientName") == "Home Assistant"
        if body and self.redirects == "refused":
            return web.json_response({"error": "invalid_request"}, status=400)
        echo = {}
        if self.redirects == "yes":
            self.redirect = body
            echo = {"redirect_uri": body["redirectUri"]}
        link = self.approval_link or f"{self.url}/d/device?user_code=WDJP-4KXR"
        return web.json_response(
            {
                "device_code": "secret",
                "user_code": "WDJP-4KXR",
                "verification_uri_complete": link,
                "expires_in": 900,
                "interval": 0.01,
                **echo,
            }
        )

    async def _poll_approval(self, request: web.Request) -> web.Response:
        body = await request.json()
        assert body["device_code"] == "secret"
        if self.redirect:
            digest = sha256(body["code_verifier"].encode()).digest()
            challenge = urlsafe_b64encode(digest).decode().rstrip("=")
            assert body["grant_type"] == "authorization_code"
            assert challenge == self.redirect["codeChallenge"]
            if body["code"] != "good":
                return web.json_response({"error": "invalid_grant"}, status=400)
            return web.json_response({"access_token": self.token})
        if error := self.approval.pop(0):
            return web.json_response({"error": error}, status=400)
        return web.json_response({"access_token": self.token, "token_type": "Bearer"})

    async def _me(self, _request: web.Request) -> web.Response:
        if self.forbidden:
            return web.json_response({"title": "Forbidden"}, status=403)
        return web.json_response({"organization": {**ORG, "slug": self.slug}})

    async def _list_checks(self, request: web.Request) -> web.Response:
        checks = list(self.checks.values())
        start = int(request.query.get("cursor", 0))
        end = start + int(request.query["limit"])
        pagination = {"cursor": str(end)} if end < len(checks) else {}
        return web.json_response({"data": checks[start:end], "pagination": pagination})

    async def _create_check(self, request: web.Request) -> web.Response:
        body = await request.json()
        uid = f"hb-{len(self.checks)}"
        check = make_check(
            uid,
            "created",
            type=body["type"],
            name=body["name"],
            period=body["period"],
            config={"token": f"beat-{uid}"},
        )
        self.checks[uid] = check
        return web.json_response(check, status=201)

    async def _get_check(self, request: web.Request) -> web.Response:
        check = self.checks.get(request.match_info["uid"])
        if check is None:
            return web.json_response({"title": "Check not found"}, status=404)
        return web.json_response(check)

    async def _patch_check(self, request: web.Request) -> web.Response:
        check = self.checks[request.match_info["uid"]]
        check.update(await request.json())
        return web.json_response(check)

    async def _availability(self, request: web.Request) -> web.Response:
        values = {"24h": 100, "7d": 99.95, "30d": 99.5}
        return web.json_response(
            {
                "data": [
                    {"period": p, "availabilityPct": values[p]}
                    for p in request.query["periods"].split(",")
                ]
            }
        )

    async def _list_incidents(self, _request: web.Request) -> web.Response:
        return web.json_response({"data": list(self.incidents.values())})

    async def _create_window(self, request: web.Request) -> web.Response:
        uid = f"mw-{len(self.windows)}"
        self.windows[uid] = {"uid": uid, "checks": [], **await request.json()}
        return web.json_response(self.windows[uid], status=201)

    async def _patch_window(self, request: web.Request) -> web.Response:
        window = self.windows.get(request.match_info["uid"])
        if window is None:
            return web.json_response({"title": "Window not found"}, status=404)
        window.update(await request.json())
        return web.json_response(window)

    async def _delete_window(self, request: web.Request) -> web.Response:
        del self.windows[request.match_info["uid"]]
        return web.Response(status=204)

    async def _set_checks(self, request: web.Request) -> web.Response:
        if self.fail_window_checks:
            return web.json_response({"title": "Boom"}, status=500)
        window = self.windows[request.match_info["uid"]]
        window["checks"] = (await request.json())["checkUids"]
        return web.Response(status=204)

    async def _beat(self, request: web.Request) -> web.Response:
        uid = request.match_info["uid"]
        assert request.headers["Authorization"] == f"Bearer beat-{uid}"
        self.beats.append(uid)
        return web.json_response({"status": "ok"})

    async def _events(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        if not self.realtime:
            await socket.close(code=4404)
            return socket
        self.sockets.append(socket)
        await socket.send_json({"type": "hello", "protocol": 2})
        entities = set()
        async for msg in socket:
            self.subscriptions.append(msg.json())
            entities.add(msg.json()["entity"])
            if entities == {"checks", "incidents"}:
                self.subscribed.set()
        return socket


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations: None) -> None:
    """Load the integration from this repository."""


@pytest.fixture
async def server(socket_enabled: None) -> AsyncGenerator[FakeSolidPing]:
    """Run the fake server."""
    fake = FakeSolidPing()
    test_server = TestServer(fake.app())
    await test_server.start_server(shutdown_timeout=0.1)
    fake.url = str(test_server.make_url("")).rstrip("/")
    yield fake
    await test_server.close()


@pytest.fixture
def entry(hass: HomeAssistant, server: FakeSolidPing) -> MockConfigEntry:
    """Return an entry on the fake server, not set up."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Acme",
        unique_id=ORG["uid"],
        data={CONF_URL: server.url, CONF_TOKEN: TOKEN, CONF_VERIFY_SSL: True},
        options={CONF_HEARTBEAT: False},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def loaded(
    hass: HomeAssistant, server: FakeSolidPing, entry: MockConfigEntry
) -> MockConfigEntry:
    """Return the entry, loaded and connected to the live updates."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await asyncio.wait_for(server.subscribed.wait(), 5)
    await hass.async_block_till_done()
    return entry
