"""GoodHome API Client (asyncio / aiohttp)."""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import json as jsonlib
import logging
import time
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://shkf02.goodhome.com"
USER_AGENT = "GoodHome/2010301 CFNetwork/3826.600.41 Darwin/24.6.0"
REQUEST_TIMEOUT = 10
# One call can chain several requests (token refresh, handshake, keep-alive,
# retry) and wait for the lock: cap the whole thing so a slow cloud can't
# hold a command for minutes.
OPERATION_TIMEOUT = 30
TOKEN_LIFETIME = 86400  # Tokens expire after 24 h
TOKEN_REFRESH_MARGIN = 3600  # Refresh 1 h before expiry


class GoodHomeError(Exception):
    """Base error raised by the GoodHome API client."""


class GoodHomeAuthError(GoodHomeError):
    """Credentials were rejected or the token could not be renewed."""


class GoodHomeConnectionError(GoodHomeError):
    """The GoodHome cloud is unreachable or answered unexpectedly."""


class _Unauthorized(Exception):
    """Internal signal: the current token was rejected (HTTP 401)."""


@dataclass
class _Response:
    """A fully read HTTP response (the connection is already released)."""

    status: int
    text: str
    headers: Mapping[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 400

    def json(self) -> Any:
        return jsonlib.loads(self.text)


class GoodHomeAPI:
    """Talks to the GoodHome cloud.

    Calls are serialized with a lock because they share the token and the
    socket.io session. The cloud needs no cookies: the session can be shared.
    """

    def __init__(self, session: aiohttp.ClientSession, email: str, password: str) -> None:
        """Initialize the API client; login() gets the token."""
        self._session = session
        self.user_id: str | None = None
        self.token: str | None = None
        self.refresh_token = None
        self.email = email
        self.password = password
        self.sid = None
        self.token_expiry = None
        self._lock = asyncio.Lock()
        # ETag/Last-Modified cache (HTTP 304)
        self._cache: dict[str, Any] = {}
        self._etags: dict[str, str] = {}
        self._last_modified: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Transport
    # ------------------------------------------------------------------

    @staticmethod
    def _base_headers() -> dict[str, str]:
        # No accept-encoding: aiohttp announces what it can decompress
        return {
            "accept": "application/json",
            "user-agent": USER_AGENT,
            "accept-language": "fr-FR,fr;q=0.9",
        }

    def _describe(self, err: Exception) -> str:
        """An error, safe for the logs and the diagnostics download.

        Never repr(): a ClientResponseError's carries the request headers,
        with the access token. Its str(), like some others, carries the URL,
        with the account id and the socket.io session id: those are removed.
        """
        if isinstance(err, aiohttp.ClientResponseError):
            text = f"HTTP {err.status} {err.message or ''}".strip()
        else:
            text = str(err)
        for secret in (self.token, self.refresh_token, self.user_id, self.sid):
            if secret:
                text = text.replace(secret, "**REDACTED**")
        return f"{type(err).__name__}: {text}" if text else type(err).__name__

    async def _send(self, method: str, url: str, **kwargs) -> _Response:
        """Send one HTTP request without following redirects.

        The token travels in custom headers (access-token, authorization) and
        the login in the body: an HTTP client would forward them to whatever
        host a redirect points to. GoodHome never redirects these calls, so
        any 3xx other than 304 (cache) is refused.
        """
        try:
            async with self._session.request(
                method,
                url,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
                **kwargs,
            ) as resp:
                response = _Response(resp.status, await resp.text(), dict(resp.headers))
        except (TimeoutError, aiohttp.ClientError) as err:
            raise GoodHomeConnectionError(f"Cannot reach GoodHome: {self._describe(err)}") from err
        except UnicodeDecodeError as err:
            raise GoodHomeConnectionError("GoodHome sent an unreadable response") from err
        if 300 <= response.status < 400 and response.status != 304:
            raise GoodHomeConnectionError(
                f"GoodHome answered with an unexpected redirect (HTTP {response.status})"
            )
        return response

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    def _is_token_expired(self) -> bool:
        """Check if token is expired or about to expire."""
        if self.token_expiry is None:
            return False
        return time.time() > (self.token_expiry - TOKEN_REFRESH_MARGIN)

    async def _post_auth(self, path: str, payload: dict) -> dict:
        """POST to an auth endpoint and return the JSON body."""
        response = await self._send(
            "POST",
            f"{BASE_URL}{path}",
            headers={**self._base_headers(), "content-type": "application/json"},
            json=payload,
        )
        if response.status in (400, 401, 403):
            raise GoodHomeAuthError(f"GoodHome rejected {path} (HTTP {response.status})")
        if not response.ok:
            raise GoodHomeConnectionError(f"GoodHome {path} failed (HTTP {response.status})")
        try:
            result = response.json()
        except ValueError as err:
            raise GoodHomeConnectionError(f"Invalid JSON from GoodHome {path}") from err
        if not isinstance(result, dict) or not result.get("token"):
            # A 200 without a token is a cloud hiccup, not a wrong password:
            # an auth error here would send the user to the re-login form.
            raise GoodHomeConnectionError(f"No token in GoodHome {path} response")
        return result

    async def login(self) -> None:
        """Login with email and password to get a new token.

        Raises GoodHomeAuthError if the credentials are rejected and
        GoodHomeConnectionError if the cloud can't be reached.
        """
        # The lock first: waiting for another call to finish doesn't eat into
        # this call's own time limit.
        async with self._lock:
            try:
                async with asyncio.timeout(OPERATION_TIMEOUT):
                    await self._login_locked()
            except TimeoutError as err:
                raise GoodHomeConnectionError(
                    f"GoodHome did not answer the login within {OPERATION_TIMEOUT}s"
                ) from err

    async def _login_locked(self) -> None:
        if not self.email or not self.password:
            raise GoodHomeAuthError("Email and password are required to log in")
        result = await self._post_auth(
            "/v1/auth/login", {"email": self.email, "password": self.password}
        )
        self.token = result["token"]
        self.user_id = result.get("id")
        self.refresh_token = result.get("refresh_token")
        self.token_expiry = time.time() + TOKEN_LIFETIME
        self.sid = None
        _LOGGER.info("Successfully logged in to GoodHome")

    async def _refresh_locked(self) -> None:
        """Refresh the access token, falling back to a full login."""
        if self.refresh_token:
            try:
                result = await self._post_auth(
                    "/v1/auth/refresh", {"refresh_token": self.refresh_token}
                )
            except GoodHomeError as err:
                _LOGGER.warning("Token refresh failed (%s), attempting full login", err)
            else:
                self.token = result["token"]
                self.refresh_token = result.get("refresh_token", self.refresh_token)
                self.token_expiry = time.time() + TOKEN_LIFETIME
                self.sid = None
                _LOGGER.info("Successfully refreshed GoodHome token")
                return
        await self._login_locked()

    # ------------------------------------------------------------------
    # Requests
    # ------------------------------------------------------------------

    @staticmethod
    def _generate_t_param() -> str:
        """Generate a t parameter similar to Socket.io."""
        alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_"
        num = int(time.time() * 1000)
        result = ""
        for _ in range(7):
            result = alphabet[num % 64] + result
            num //= 64
        return result

    async def _connect_socket(self) -> None:
        """Establish a Socket.io session (required by the cloud before API calls)."""
        headers = {
            **self._base_headers(),
            "accept": "*/*",
            "authorization": f"Bearer {self.token}",
        }
        base = f"{BASE_URL}/socket.io-v2/?EIO=3&transport=polling&userId={self.user_id}"

        response = await self._send("GET", f"{base}&t={self._generate_t_param()}", headers=headers)
        if response.status == 401:
            raise _Unauthorized
        if not response.ok:
            raise GoodHomeConnectionError(
                f"Socket.io handshake failed (HTTP {response.status})"
            )

        marker = '"sid":"'
        text = response.text
        start = text.find(marker)
        end = text.find('"', start + len(marker)) if start != -1 else -1
        if end == -1:
            raise GoodHomeConnectionError("No session id in Socket.io handshake")
        self.sid = text[start + len(marker) : end]

        # Keep the session alive
        await self._send("GET", f"{base}&t={self._generate_t_param()}&sid={self.sid}", headers=headers)

    async def _attempt(self, method, url, json, extra_headers) -> _Response:
        await self._connect_socket()
        headers = {
            **self._base_headers(),
            # What the official app uses instead of Authorization: Bearer
            "access-token": self.token,
            **(extra_headers or {}),
        }
        if json is not None:
            headers["content-type"] = "application/json"
        response = await self._send(method, url, headers=headers, json=json)
        if response.status == 401:
            raise _Unauthorized
        return response

    async def _request_locked(self, method, url, *, json=None, extra_headers=None) -> _Response:
        """Send a request, renewing the token once if it was rejected."""
        if not self.token or self._is_token_expired():
            await self._refresh_locked()
        try:
            return await self._attempt(method, url, json, extra_headers)
        except _Unauthorized:
            _LOGGER.info("GoodHome token rejected, renewing it")
        await self._refresh_locked()
        try:
            return await self._attempt(method, url, json, extra_headers)
        except _Unauthorized as err:
            raise GoodHomeAuthError("GoodHome rejected the renewed token") from err

    async def _get_cached(
        self, cache_key: str, url: str, label: str, parse: Callable[[Any], Any]
    ) -> Any:
        """GET with ETag / Last-Modified support (HTTP 304).

        label names the request in errors: URLs carry the account id.
        """
        async with self._lock:
            try:
                async with asyncio.timeout(OPERATION_TIMEOUT):
                    return await self._get_cached_locked(cache_key, url, label, parse)
            except TimeoutError as err:
                raise GoodHomeConnectionError(
                    f"GoodHome did not send the {label} within {OPERATION_TIMEOUT}s"
                ) from err

    async def _get_cached_locked(
        self, cache_key: str, url: str, label: str, parse: Callable[[Any], Any]
    ) -> Any:
        """Body of _get_cached, run under the lock."""
        conditional = {}
        if cache_key in self._cache:
            if cache_key in self._etags:
                conditional["If-None-Match"] = self._etags[cache_key]
            if cache_key in self._last_modified:
                conditional["If-Modified-Since"] = self._last_modified[cache_key]

        response = await self._request_locked("GET", url, extra_headers=conditional)

        if response.status == 304 and cache_key in self._cache:
            return self._cache[cache_key]
        if not response.ok:
            raise GoodHomeConnectionError(f"Reading the {label} failed (HTTP {response.status})")

        try:
            result = parse(response.json())
        except (ValueError, AttributeError, TypeError) as err:
            raise GoodHomeConnectionError(f"Invalid {label} from GoodHome") from err

        if "ETag" in response.headers:
            self._etags[cache_key] = response.headers["ETag"]
        if "Last-Modified" in response.headers:
            self._last_modified[cache_key] = response.headers["Last-Modified"]
        self._cache[cache_key] = result
        return result

    def _clear_cache(self) -> None:
        """Forget the cached responses: the next read fetches them again."""
        self._cache.clear()
        self._etags.clear()
        self._last_modified.clear()

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_device(device: dict) -> dict:
        return {
            "id": device.get("_id"),
            "name": device.get("name"),
            "type": device.get("type"),
            "connected": device.get("connected", False),
            "state": device.get("state", {}),
        }

    async def get_devices(self) -> list[dict]:
        """Get all devices. Raises GoodHomeError on failure."""
        return await self._get_cached(
            f"devices_{self.user_id}",
            f"{BASE_URL}/v1/users/{self.user_id}/devices",
            "devices list",
            lambda data: [self._parse_device(d) for d in data.get("devices", [])],
        )

    # ------------------------------------------------------------------
    # Writing
    # ------------------------------------------------------------------

    async def _patch_state(self, device_id, parameters: dict) -> bool:
        """PATCH device parameters. Returns True on success."""
        url = f"{BASE_URL}/v1/devices/{device_id}/state"
        try:
            # The lock first, as in login()
            async with self._lock, asyncio.timeout(OPERATION_TIMEOUT):
                try:
                    response = await self._request_locked(
                        "PATCH", url, json={"parameters": parameters}
                    )
                finally:
                    # The next refresh must read the new state, not a 304
                    self._clear_cache()
        except TimeoutError:
            _LOGGER.error(
                "Failed to set %s on device %s: no answer within %ss",
                parameters,
                device_id,
                OPERATION_TIMEOUT,
            )
            return False
        except GoodHomeError as err:
            _LOGGER.error("Failed to set %s on device %s: %s", parameters, device_id, err)
            return False

        if not response.ok:
            _LOGGER.error(
                "Failed to set %s on device %s: HTTP %s",
                parameters,
                device_id,
                response.status,
            )
            return False
        _LOGGER.info("Set %s on device %s", parameters, device_id)
        return True

    async def set_temperature(self, device_id, temperature) -> bool:
        """Set target temperature (override mode) for a device."""
        return await self._patch_state(
            device_id, {"overrideTemp": temperature, "targetMode": 8}
        )

    async def set_mode(self, device_id, mode) -> bool:
        """Set targetMode for a device."""
        return await self._patch_state(device_id, {"targetMode": mode})

    async def identify_device(self, device_id) -> bool:
        """Make the device beep for identification."""
        return await self._patch_state(device_id, {"ping": 1})

    async def set_parameter(self, device_id, parameter_name, value) -> bool:
        """Set a generic parameter (bool stays bool, int stays int)."""
        return await self._patch_state(device_id, {parameter_name: value})

    async def set_parameters(self, device_id, parameters: dict) -> bool:
        """Set several parameters in one request."""
        return await self._patch_state(device_id, dict(parameters))

    async def set_setpoint(self, device_id, temp_type, temperature) -> bool:
        """Set a temperature setpoint (comfTemp, ecoTemp, antifTemp)."""
        return await self._patch_state(device_id, {temp_type: round(float(temperature), 1)})
