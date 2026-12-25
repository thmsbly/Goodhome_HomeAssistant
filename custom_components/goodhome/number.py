"""GoodHome numbers: a radiator's setpoints, and the duration of the global short absence."""
from __future__ import annotations

from datetime import timedelta

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberMode,
    RestoreNumber,
)
from homeassistant.const import EntityCategory, UnitOfTemperature, UnitOfTime

from .central import GoodHomeAccountEntity
from .const import MAX_SHORT_ABSENCE, MIN_SHORT_ABSENCE
from .entity import GoodHomeConfirmMixin, GoodHomeEntity, async_add_devices

# One command at a time per platform: the cloud serializes them anyway
PARALLEL_UPDATES = 1

# (API parameter, translation key); icons in icons.json
SETPOINTS = [
    ("comfTemp", "comfort_temperature"),
    ("ecoTemp", "eco_temperature"),
    ("antifTemp", "antifreeze_temperature"),
]


def _entities(coordinator, api, device):
    return [GoodHomeTemperatureNumber(coordinator, api, device, *spec) for spec in SETPOINTS]


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the platform (config entry); radiators added later appear on their own."""
    async_add_entities([GoodHomeShortAbsenceDuration(entry, "short_absence_duration")])
    async_add_devices(entry, async_add_entities, _entities)


class GoodHomeTemperatureNumber(GoodHomeConfirmMixin, GoodHomeEntity, NumberEntity):
    """Representation of a GoodHome Temperature Number."""

    # Radiator settings: listed under "Configuration" on the device page
    _attr_entity_category = EntityCategory.CONFIG
    # Kept in the state (templates) but out of the history: the database
    # recorded these values, already available elsewhere, on every refresh.
    _unrecorded_attributes = frozenset({"parameter", "target_temp", "current_temp"})

    def __init__(self, coordinator, api, device, parameter_name, translation_key):
        """Initialize the number."""
        super().__init__(coordinator, device)
        self._api = api
        self._parameter_name = parameter_name
        self._attr_translation_key = translation_key
        self._attr_has_entity_name = True
        self._attr_unique_id = f"goodhome_{device['id']}_{parameter_name}"
        self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
        self._attr_mode = NumberMode.BOX
        self._attr_native_step = 0.5

        # Same limits for every setpoint: 7-30 °C
        self._attr_native_min_value = 7.0
        self._attr_native_max_value = 30.0

        self._optimistic_value = None

    @property
    def native_value(self):
        """Return the current value."""
        # Use the optimistic value while a command is pending
        if self._optimistic_value is not None:
            return self._optimistic_value

        device = self._get_device()
        if device and device.get("state"):
            state = device["state"]
            return state.get(self._parameter_name)
        return None

    async def async_set_native_value(self, value: float) -> None:
        """Set new temperature value."""
        # HA checks min/max but not the step: 19.25 would be sent as 19.2
        # and never confirmed. Snap to the 0.5 °C step the radiator uses.
        value = round(float(value) * 2) / 2
        serial = self._async_start_command()
        self._optimistic_value = value
        self.async_write_ha_state()

        def check():
            device = self._get_device()
            if not device or not device.get("state"):
                return False
            current = device["state"].get(self._parameter_name)
            return current is not None and abs(current - value) < 0.05

        await self._async_send_and_confirm(
            serial,
            lambda: self._api.set_setpoint(self._device_id, self._parameter_name, value),
            check,
            f"{self._parameter_name}={value}",
            self._clear_optimistic_value,
        )

    def _clear_optimistic_value(self):
        self._optimistic_value = None

    _async_drop_pending = _clear_optimistic_value

    @property
    def extra_state_attributes(self):
        """Return extra state attributes."""
        device = self._get_device()
        if device and device.get("state"):
            state = device["state"]
            attrs = {
                "parameter": self._parameter_name,
                "target_temp": state.get("targetTemp"),
                "current_temp": state.get("currentTemp"),
            }

            return attrs
        return {}


class GoodHomeShortAbsenceDuration(GoodHomeAccountEntity, RestoreNumber):
    """How long "Start short absence" sends every radiator away, in hours.

    Kept in Home Assistant only (restored after a restart): no radiator holds it.
    """

    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_mode = NumberMode.BOX
    _attr_native_step = 1
    # Same limits as the GoodHome app's short absence
    _attr_native_min_value = MIN_SHORT_ABSENCE / timedelta(hours=1)
    _attr_native_max_value = MAX_SHORT_ABSENCE / timedelta(hours=1)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        hours = last.native_value if last is not None else None
        if hours is not None and self.native_min_value <= hours <= self.native_max_value:
            self._central.short_absence = timedelta(hours=hours)

    @property
    def native_value(self) -> float:
        return self._central.short_absence / timedelta(hours=1)

    async def async_set_native_value(self, value: float) -> None:
        self._central.short_absence = timedelta(hours=value)
        self.async_write_ha_state()
