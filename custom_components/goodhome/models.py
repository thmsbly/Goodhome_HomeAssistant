"""Runtime data of a loaded GoodHome entry (entry.runtime_data)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DEFAULT_SHORT_ABSENCE
from .goodhome_api import GoodHomeAPI

# Polls the account: one dict per radiator (id, name, connected, state...)
GoodHomeCoordinator = DataUpdateCoordinator[list[dict[str, Any]]]


@dataclass
class CentralSettings:
    """What the account device's inputs hold, for its absence buttons."""

    # End of the long absence that "Start long absence" sends (aware, UTC)
    long_absence_end: datetime | None = None
    # Duration of the short absence that "Start short absence" sends
    short_absence: timedelta = DEFAULT_SHORT_ABSENCE


@dataclass
class GoodHomeData:
    """What the platforms, services and options flow need from a loaded entry."""

    coordinator: GoodHomeCoordinator
    api: GoodHomeAPI
    # Options at load time: changing the options reloads the entry
    options: dict[str, Any] = field(default_factory=dict)
    central: CentralSettings = field(default_factory=CentralSettings)


type GoodHomeConfigEntry = ConfigEntry[GoodHomeData]


_SESSION_KEY = "goodhome_session"


@callback
def async_get_goodhome_session(hass: HomeAssistant) -> aiohttp.ClientSession:
    """One session for every GoodHome call, without cookies.

    The cloud authenticates with the token header and never needed cookies
    (the original client sent none). A cookie-less session can't mix two
    accounts, and Home Assistant closes it at shutdown.
    """
    if (session := hass.data.get(_SESSION_KEY)) is None:
        session = hass.data[_SESSION_KEY] = async_create_clientsession(
            hass, cookie_jar=aiohttp.DummyCookieJar()
        )
    return session
