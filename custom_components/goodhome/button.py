"""GoodHome buttons: identify a radiator, start or end absences of one or all of them."""
from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import ATTR_ENTITY_ID, EntityCategory
from homeassistant.util import dt as dt_util

from .central import GoodHomeAccountEntity, away, online_radiators, radiator_entity_ids
from .const import DOMAIN, MAX_LONG_ABSENCE
from .entity import GoodHomeEntity, async_add_devices, translated_error
from .goodhome_api import GoodHomeError
from .services import (
    ATTR_DURATION,
    ATTR_UNTIL,
    SERVICE_END_ABSENCE,
    SERVICE_SET_LONG_ABSENCE,
    SERVICE_SET_SHORT_ABSENCE,
)

# One press at a time: each sends commands through the thermostats
PARALLEL_UPDATES = 1


def _entities(coordinator, api, device):
    return [GoodHomeEndAbsenceButton(coordinator, device), GoodHomeIdentifyButton(coordinator, api, device)]


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the platform (config entry); radiators added later appear on their own."""
    async_add_entities([
        GoodHomeEndAllAbsencesButton(entry, "end_all_absences"),
        GoodHomeStartLongAbsenceButton(entry, "start_long_absence"),
        GoodHomeStartShortAbsenceButton(entry, "start_short_absence"),
    ])
    async_add_devices(entry, async_add_entities, _entities)


async def _async_end_absences(hass, devices: list[dict]) -> None:
    """End the absence of these radiators through their thermostats.

    goodhome.end_absence shows the change on the thermostat right away and
    confirms it in the background, like any other thermostat command.
    """
    await hass.services.async_call(
        DOMAIN,
        SERVICE_END_ABSENCE,
        {ATTR_ENTITY_ID: radiator_entity_ids(hass, devices)},
        blocking=True,
    )


class GoodHomeEndAbsenceButton(GoodHomeEntity, ButtonEntity):
    """End this radiator's short or long absence: back to its schedule."""

    _attr_has_entity_name = True
    _attr_translation_key = "end_absence"

    def __init__(self, coordinator, device):
        super().__init__(coordinator, device)
        self._attr_unique_id = f"goodhome_{device['id']}_end_absence"

    async def async_press(self) -> None:
        device = self._get_device()
        if device is None or not away(self.hass, device):
            raise translated_error("not_in_absence", invalid_request=True, name=self._device_name)
        await _async_end_absences(self.hass, [device])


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


class GoodHomeEndAllAbsencesButton(GoodHomeAccountEntity, ButtonEntity):
    """End the absence of every radiator in one; the others keep their mode."""

    async def async_press(self) -> None:
        absent = [device for device in online_radiators(self.coordinator) if away(self.hass, device)]
        if not absent:
            raise translated_error("no_absence", invalid_request=True)
        await _async_end_absences(self.hass, absent)


class GoodHomeStartLongAbsenceButton(GoodHomeAccountEntity, ButtonEntity):
    """Every radiator in a long absence, until the account device's end date."""

    async def async_press(self) -> None:
        end = self._central.long_absence_end
        if end is None:
            raise translated_error("long_absence_end_missing", invalid_request=True)
        now = dt_util.utcnow()
        if end <= now:
            raise translated_error("long_absence_end_past", invalid_request=True)
        if end > now + MAX_LONG_ABSENCE:
            raise translated_error("long_absence_end_too_far", invalid_request=True)
        await self.hass.services.async_call(
            DOMAIN,
            SERVICE_SET_LONG_ABSENCE,
            {
                ATTR_ENTITY_ID: radiator_entity_ids(self.hass, online_radiators(self.coordinator)),
                ATTR_UNTIL: end,
            },
            blocking=True,
        )


class GoodHomeStartShortAbsenceButton(GoodHomeAccountEntity, ButtonEntity):
    """Every radiator in a short absence, for the account device's duration."""

    async def async_press(self) -> None:
        await self.hass.services.async_call(
            DOMAIN,
            SERVICE_SET_SHORT_ABSENCE,
            {
                ATTR_ENTITY_ID: radiator_entity_ids(self.hass, online_radiators(self.coordinator)),
                ATTR_DURATION: self._central.short_absence,
            },
            blocking=True,
        )
