"""The account device: controls that act on every radiator at once."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Iterable

from homeassistant.components.climate import PRESET_AWAY
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SCHEDULE_TARGET_MODES
from .entity import (
    account_device_info,
    as_bool,
    climate_unique_id,
    in_absence,
    translated_error,
)
from .models import CentralSettings, GoodHomeConfigEntry, GoodHomeCoordinator

# House modes: Auto puts every radiator back on its schedule; the others are
# manual modes, kept until changed (targetMode the radiators report).
HOUSE_MODE_AUTO = "auto"
HOUSE_MODE_TARGET_MODES = {"comfort": 1, "eco": 2, "frost": 3}
HOUSE_MODES = [HOUSE_MODE_AUTO, *HOUSE_MODE_TARGET_MODES]
# Each manual house mode is the radiator selector's manual option
HOUSE_MODE_OPTIONS = {"comfort": "manual_comfort", "eco": "manual_eco", "frost": "manual_frost"}


def house_mode(device: dict) -> str | None:
    """The house mode a radiator is in, or None (absence, forced or unknown mode)."""
    target_mode = (device.get("state") or {}).get("targetMode")
    if target_mode in SCHEDULE_TARGET_MODES:
        return HOUSE_MODE_AUTO
    return next((mode for mode, value in HOUSE_MODE_TARGET_MODES.items() if value == target_mode), None)


def online_radiators(coordinator: GoodHomeCoordinator) -> list[dict]:
    """Radiators that can take a command: an offline one's entities are unavailable."""
    return [
        device
        for device in coordinator.data or []
        if as_bool(device.get("connected")) is True and device.get("state")
    ]


def away(hass: HomeAssistant, device: dict) -> bool:
    """In an absence, or about to be: one just sent, that the cloud doesn't report yet."""
    if in_absence(device):
        return True
    entity_id = er.async_get(hass).async_get_entity_id("climate", DOMAIN, climate_unique_id(device["id"]))
    state = hass.states.get(entity_id) if entity_id else None
    return state is not None and state.attributes.get("preset_mode") == PRESET_AWAY


def radiator_entity_ids(hass: HomeAssistant, devices: list[dict]) -> list[str]:
    """Entity ids of these radiators' thermostats."""
    registry = er.async_get(hass)
    entity_ids = [
        entity_id
        for device in devices
        if (entity_id := registry.async_get_entity_id("climate", DOMAIN, climate_unique_id(device["id"])))
    ]
    if not entity_ids:
        raise translated_error("thermostat_not_found")
    return entity_ids


async def async_on_every_radiator(commands: Iterable[Awaitable[None]]) -> None:
    """Send a command to every radiator, even after one fails; then raise the first error."""
    results = await asyncio.gather(*commands, return_exceptions=True)
    errors = [result for result in results if isinstance(result, BaseException)]
    if errors:
        raise errors[0]


class GoodHomeAccountEntity(CoordinatorEntity[GoodHomeCoordinator]):
    """An entity of the account device, named by its translation key."""

    _attr_has_entity_name = True

    def __init__(self, entry: GoodHomeConfigEntry, key: str) -> None:
        super().__init__(entry.runtime_data.coordinator)
        self._central: CentralSettings = entry.runtime_data.central
        self._attr_translation_key = key
        self._attr_unique_id = f"goodhome_{entry.entry_id}_{key}"
        self._attr_device_info: DeviceInfo = account_device_info(entry.entry_id)
