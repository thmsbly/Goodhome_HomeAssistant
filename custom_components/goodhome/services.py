"""Actions (services) of the GoodHome integration."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_platform import EntityPlatform
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .const import DOMAIN, MAX_LONG_ABSENCE, MAX_SHORT_ABSENCE, MIN_SHORT_ABSENCE
from .entity import translated_error
from .goodhome_api import GoodHomeError

try:
    from homeassistant.helpers.service import async_register_platform_entity_service
except ImportError:  # Older Home Assistant: registered by the climate platform
    async_register_platform_entity_service = None  # type: ignore[assignment]

SERVICE_IDENTIFY_DEVICE = "identify_device"
SERVICE_SET_SHORT_ABSENCE = "set_short_absence"
SERVICE_SET_LONG_ABSENCE = "set_long_absence"
SERVICE_END_ABSENCE = "end_absence"

ATTR_DEVICE_ID = "device_id"
ATTR_DURATION = "duration"
ATTR_UNTIL = "until"

IDENTIFY_SCHEMA = vol.Schema({vol.Required(ATTR_DEVICE_ID): cv.string})


def _short_absence_duration(value) -> timedelta:
    duration = cv.positive_time_period(value)
    if not MIN_SHORT_ABSENCE <= duration <= MAX_SHORT_ABSENCE:
        raise vol.Invalid("duration must be between 1 hour and 3 days")
    return duration


def _long_absence_end(value):
    """End of a long absence; without a time zone, Home Assistant's."""
    end = dt_util.as_utc(cv.datetime(value))
    now = dt_util.utcnow()
    if end <= now:
        raise vol.Invalid("the end of the absence must be in the future")
    if end > now + MAX_LONG_ABSENCE:
        raise vol.Invalid("the end of the absence must be within a year")
    return end


# Thermostat actions: (action, fields, GoodHomeClimate method)
CLIMATE_SERVICES: tuple[tuple[str, dict[str | vol.Marker, Any], str], ...] = (
    (
        SERVICE_SET_SHORT_ABSENCE,
        {vol.Required(ATTR_DURATION): _short_absence_duration},
        "async_set_short_absence",
    ),
    (SERVICE_SET_LONG_ABSENCE, {vol.Required(ATTR_UNTIL): _long_absence_end}, "async_set_long_absence"),
    (SERVICE_END_ABSENCE, {}, "async_end_absence"),
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions once, when Home Assistant loads the integration.

    Registered here rather than when an entry loads, so automations that use
    them validate even while the account is still connecting.
    """

    async def async_identify_device(call: ServiceCall) -> None:
        await _async_identify_device(hass, call)

    hass.services.async_register(
        DOMAIN, SERVICE_IDENTIFY_DEVICE, async_identify_device, schema=IDENTIFY_SCHEMA
    )
    if async_register_platform_entity_service is None:
        return
    for name, schema, method in CLIMATE_SERVICES:
        async_register_platform_entity_service(
            hass, DOMAIN, name, entity_domain=Platform.CLIMATE, schema=schema, func=method
        )


@callback
def async_register_climate_services(platform: EntityPlatform) -> None:
    """Older Home Assistant: register the thermostat actions with the platform."""
    if async_register_platform_entity_service is not None:
        return  # Already registered by async_setup_services
    for name, schema, method in CLIMATE_SERVICES:
        platform.async_register_entity_service(name, schema, method)


async def _async_identify_device(hass: HomeAssistant, call: ServiceCall) -> None:
    """Make a radiator blink. Only ids of known radiators are sent to the cloud."""
    device_id = call.data[ATTR_DEVICE_ID]
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        runtime = entry.runtime_data
        if any(device["id"] == device_id for device in runtime.coordinator.data or []):
            try:
                await runtime.api.identify_device(device_id)
            except GoodHomeError as err:
                raise translated_error(
                    "command_failed", entity=device_id, command="identify", error=err
                ) from err
            return
    raise translated_error("unknown_device", invalid_request=True, device_id=device_id)
