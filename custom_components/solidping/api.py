"""Minimal asynchronous client of the SolidPing API."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import aiohttp
from yarl import URL

PAGE_SIZE = 100
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)
CODE_GRANT = "authorization_code"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


class SolidPingError(Exception):
    """The API could not be reached, or refused the request."""


class SolidPingAuthError(SolidPingError):
    """The API token is missing, invalid or expired."""


class SolidPingForbiddenError(SolidPingError):
    """The token is valid but its owner may not do this."""


class SolidPingNotFoundError(SolidPingError):
    """The resource does not exist."""


class SolidPingApprovalError(SolidPingError):
    """The approval of a token is pending or failed (RFC 8628, section 3.5)."""

    def __init__(self, code: str) -> None:
        """Keep the error code."""
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Approval:
    """A token that the user has to approve in SolidPing."""

    device_code: str
    user_code: str
    url: str
    expires_in: float
    interval: float
    # SolidPing sends the browser back with a code, instead of being polled.
    redirects: bool = False


def normalize_url(url: str) -> str:
    """Return the base URL of a server, whatever page of it was pasted."""
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    try:
        parsed = URL(url)
        if parsed.scheme not in ("http", "https") or not parsed.host:
            raise ValueError(url)
        return str(parsed.origin())
    except ValueError as err:
        raise ValueError(f"Invalid URL: {url}") from err


def browser_url(base: str, link: str) -> str:
    """Return a page of the server at an address that the browser can open.

    The server gives its public address, which can differ from the one Home
    Assistant uses. A server that was not told its address says localhost.
    """
    page, server = URL(link), URL(base)
    if page.scheme in ("http", "https") and (
        page.host not in LOOPBACK_HOSTS or server.host in LOOPBACK_HOSTS
    ):
        return str(page)
    return str(server.with_path(page.path).with_query(page.query))


class SolidPingClient:
    """Calls the API of one organization, the one the token belongs to."""

    def __init__(
        self, session: aiohttp.ClientSession, url: str, token: str = ""
    ) -> None:
        """Initialize the client."""
        self._session = session
        self._base = f"{url}/api/v1"
        self._url = url
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.org = ""

    def _org_url(self, path: str) -> str:
        return f"{self._base}/orgs/{quote(self.org, safe='')}{path}"

    async def _request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        try:
            async with self._session.request(
                method,
                url,
                headers=headers or self._headers,
                params=params,
                json=json,
                timeout=REQUEST_TIMEOUT,
            ) as resp:
                if resp.status >= HTTPStatus.BAD_REQUEST:
                    await self._raise(resp)
                if resp.status == HTTPStatus.NO_CONTENT:
                    return None
                return await resp.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise SolidPingError(f"{type(err).__name__}: {err}") from err

    @staticmethod
    async def _raise(resp: aiohttp.ClientResponse) -> None:
        try:
            body = await resp.json(content_type=None)
        except ValueError:
            body = None
        if isinstance(body, dict) and isinstance(body.get("error"), str):
            raise SolidPingApprovalError(body["error"])
        message = f"HTTP {resp.status}"
        if isinstance(body, dict) and body.get("title"):
            message = str(body["title"])
            details = [
                f"{f.get('name')}: {f.get('message')}" for f in body.get("fields") or []
            ]
            if details:
                message = f"{message} ({', '.join(details)})"
        error = {
            HTTPStatus.UNAUTHORIZED: SolidPingAuthError,
            HTTPStatus.FORBIDDEN: SolidPingForbiddenError,
            HTTPStatus.NOT_FOUND: SolidPingNotFoundError,
        }.get(HTTPStatus(resp.status), SolidPingError)
        raise error(message)

    async def _list(
        self, path: str, size_param: str, params: dict[str, str]
    ) -> list[dict[str, Any]]:
        """Read every page of a list."""
        items: dict[str, dict[str, Any]] = {}
        cursor = ""
        while True:
            query = {**params, size_param: str(PAGE_SIZE)}
            if cursor:
                query["cursor"] = cursor
            page = await self._request("GET", self._org_url(path), params=query)
            data = page.get("data") or []
            items.update({item["uid"]: item for item in data})
            following = (page.get("pagination") or {}).get("cursor") or ""
            if len(data) < PAGE_SIZE or not following or following == cursor:
                return list(items.values())
            cursor = following

    async def async_request_approval(
        self, name: str, redirect: dict[str, str] | None = None
    ) -> Approval:
        """Ask for a token, which the user approves in SolidPing.

        With a redirect, SolidPing sends the browser back to it. A server that
        does not know the redirect refuses it, or ignores it when it is older.
        """
        url = f"{self._base}/auth/device"
        body: dict[str, Any] = {}
        if redirect:
            try:
                body = await self._request(
                    "POST", url, json={"clientName": name, **redirect}
                )
            except SolidPingApprovalError as err:
                if err.code != "invalid_request":
                    raise
        if not body:
            body = await self._request("POST", url, json={"clientName": name})
        try:
            return Approval(
                device_code=body["device_code"],
                user_code=body["user_code"],
                url=browser_url(self._url, body["verification_uri_complete"]),
                expires_in=float(body["expires_in"]),
                interval=float(body.get("interval", 5)),
                redirects=bool(body.get("redirect_uri")),
            )
        except (KeyError, TypeError, ValueError) as err:
            raise SolidPingError("Unexpected answer to the token request") from err

    async def async_exchange_code(
        self, approval: Approval, code: str, verifier: str
    ) -> str:
        """Return the token, for the code that came with the redirect."""
        body = await self._request(
            "POST",
            f"{self._base}/auth/device/token",
            json={
                "grant_type": CODE_GRANT,
                "device_code": approval.device_code,
                "code": code,
                "code_verifier": verifier,
            },
        )
        return body["access_token"]

    async def async_wait_for_token(self, approval: Approval) -> str:
        """Return the token once the user has approved it."""
        interval = approval.interval
        try:
            async with asyncio.timeout(approval.expires_in):
                while True:
                    await asyncio.sleep(interval)
                    try:
                        body = await self._request(
                            "POST",
                            f"{self._base}/auth/device/token",
                            json={
                                "grant_type": DEVICE_GRANT,
                                "device_code": approval.device_code,
                            },
                        )
                    except SolidPingApprovalError as err:
                        if err.code == "slow_down":
                            interval += 5
                        elif err.code != "authorization_pending":
                            raise
                    except SolidPingError:
                        # The server may be restarting: the request survives it.
                        continue
                    else:
                        return body["access_token"]
        except TimeoutError as err:
            raise SolidPingApprovalError("expired_token") from err

    async def async_identify(self) -> dict[str, Any]:
        """Return the token's organization, and use its current slug from now on.

        A token belongs to one organization. Its slug can be renamed, its uid
        never changes.
        """
        me = await self._request("GET", f"{self._base}/auth/me")
        org = me.get("organization")
        if not org or not org.get("slug"):
            raise SolidPingAuthError("The token belongs to no organization")
        self.org = org["slug"]
        return org

    async def async_get_checks(self) -> list[dict[str, Any]]:
        """Return every check, with its last result."""
        return await self._list("/checks", "limit", {"with": "last_result"})

    async def async_get_active_incidents(self) -> list[dict[str, Any]]:
        """Return the incidents that are open now."""
        return await self._list(
            "/incidents", "size", {"state": "active", "with": "check"}
        )

    async def async_get_uptime(
        self, check_uid: str, periods: tuple[str, ...]
    ) -> dict[str, float | None]:
        """Return the availability in percent of a check, per period."""
        body = await self._request(
            "GET",
            self._org_url(f"/checks/{check_uid}/availability"),
            params={"periods": ",".join(periods)},
        )
        return {p["period"]: p.get("availabilityPct") for p in body.get("data") or []}

    async def async_get_check(self, check_uid: str) -> dict[str, Any]:
        """Return one check."""
        return await self._request("GET", self._org_url(f"/checks/{check_uid}"))

    async def async_set_check_enabled(self, check_uid: str, enabled: bool) -> None:
        """Resume or pause a check."""
        await self._request(
            "PATCH", self._org_url(f"/checks/{check_uid}"), json={"enabled": enabled}
        )

    async def async_create_heartbeat_check(
        self, name: str, period: str
    ) -> dict[str, Any]:
        """Create a heartbeat check. Its config carries the ping token."""
        return await self._request(
            "POST",
            self._org_url("/checks"),
            json={"name": name, "type": "heartbeat", "period": period, "config": {}},
        )

    async def async_send_heartbeat(self, check_uid: str, token: str) -> None:
        """Ping a heartbeat check, with the token of that check."""
        await self._request(
            "POST",
            f"{self._base}/heartbeat/{quote(self.org, safe='')}/{check_uid}",
            headers={"Authorization": f"Bearer {token}"},
            json={"message": "Home Assistant is running"},
        )

    async def async_start_maintenance(
        self,
        title: str,
        start: str,
        end: str,
        check_uids: list[str],
        description: str | None = None,
    ) -> dict[str, Any]:
        """Open a maintenance window on checks, or on all of them when empty."""
        body = {"title": title, "startAt": start, "endAt": end}
        if description:
            body["description"] = description
        window = await self._request(
            "POST", self._org_url("/maintenance-windows"), json=body
        )
        if not check_uids:
            return window

        # A window without checks covers the whole organization, so one whose
        # checks could not be set must not stay.
        path = self._org_url(f"/maintenance-windows/{window['uid']}")
        try:
            await self._request("PUT", f"{path}/checks", json={"checkUids": check_uids})
        except SolidPingError, asyncio.CancelledError:
            await asyncio.shield(self._request("DELETE", path))
            raise
        return window

    async def async_end_maintenance(self, window_uid: str, end: str) -> None:
        """End a maintenance window."""
        await self._request(
            "PATCH",
            self._org_url(f"/maintenance-windows/{quote(window_uid, safe='')}"),
            json={"endAt": end},
        )

    async def async_connect_events(self) -> aiohttp.ClientWebSocketResponse:
        """Open the live update websocket."""
        try:
            return await self._session.ws_connect(
                self._org_url("/events/ws"),
                headers=self._headers,
                heartbeat=30,
                timeout=aiohttp.ClientWSTimeout(ws_close=10),
            )
        except aiohttp.WSServerHandshakeError as err:
            if err.status == HTTPStatus.UNAUTHORIZED:
                raise SolidPingAuthError("Invalid or expired token") from err
            raise SolidPingError(f"HTTP {err.status}") from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise SolidPingError(f"{type(err).__name__}: {err}") from err
