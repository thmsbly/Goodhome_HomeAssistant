"""GoodHome buttons: identify a radiator, end the absence of one or all of them."""
from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import ATTR_ENTITY_ID, EntityCategory
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .entity import (
    GoodHomeEntity,
    account_device_info,
    async_add_devices,
    climate_unique_id,
    in_absence,
    translated_error,
)
from .goodhome_api import GoodHomeError
from .models import GoodHomeCoordinator
from .services import SERVICE_END_ABSENCE

# One press at a time: each sends commands through the thermostats
PARALLEL_UPDATES = 1


def _entities(coordinator, api, device):
    return [GoodHomeEndAbsenceButton(coordinator, device), GoodHomeIdentifyButton(coordinator, api, device)]


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the platform (config entry); radiators added later appear on their own."""
    async_add_entities([GoodHomeEndAllAbsencesButton(entry.runtime_data.coordinator, entry.entry_id)])
    async_add_devices(entry, async_add_entities, _entities)


async def _async_end_absences(hass, device_ids: list[str]) -> None:
    """End the absence of these radiators through their thermostats.

    goodhome.end_absence shows the change on the thermostat right away and
    confirms it in the background, like any other thermostat command.
    """
    registry = er.async_get(hass)
    entity_ids = [
        entity_id
        for device_id in device_ids
        if (entity_id := registry.async_get_entity_id("climate", DOMAIN, climate_unique_id(device_id)))
    ]
    if not entity_ids:
        raise translated_error("thermostat_not_found")
    await hass.services.async_call(
        DOMAIN, SERVICE_END_ABSENCE, {ATTR_ENTITY_ID: entity_ids}, blocking=True
    )


class GoodHomeEndAbsenceButton(GoodHomeEntity, ButtonEntity):
    """End this radiator's short or long absence: back to its schedule."""

    _attr_has_entity_name = True
    _attr_translation_key = "end_absence"

    def __init__(self, coordinator, device):
        super().__init__(coordinator, device)
        self._attr_unique_id = f"goodhome_{device['id']}_end_absence"

    async def async_press(self) -> None:
        if not in_absence(self._get_device()):
            raise translated_error("not_in_absence", invalid_request=True, name=self._device_name)
        await _async_end_absences(self.hass, [self._device_id])


class GoodHomeIdentifyButton(GoodHomeEntity, ButtonEntity):
    """Make the radiator blink, to find which one is which."""

    _attr_has_entity_name = True
    _attr_device_class = ButtonDeviceClass.IDENTIFY
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, api, device):
        super().__init__(coordinator, device)
        self._api = api
        self._attr_unique_id = f"goodhome_{device['id']}_identify"

    async def async_press(self) -> None:
        try:
            await self._api.identify_device(self._device_id)
        except GoodHomeError as err:
            raise translated_error(
                "command_failed", entity=self.entity_id, command="identify", error=err
            ) from err


class GoodHomeEndAllAbsencesButton(CoordinatorEntity[GoodHomeCoordinator], ButtonEntity):
    """End the absence of every radiator in one; the others keep their mode."""

    _attr_has_entity_name = True
    _attr_translation_key = "end_all_absences"

    def __init__(self, coordinator, entry_id: str):
        super().__init__(coordinator)
        self._attr_unique_id = f"goodhome_{entry_id}_end_all_absences"
        self._attr_device_info = account_device_info(entry_id)

    async def async_press(self) -> None:
        away = [device["id"] for device in self.coordinator.data or [] if in_absence(device)]
        if not away:
            raise translated_error("no_absence", invalid_request=True)
        await _async_end_absences(self.hass, away)
