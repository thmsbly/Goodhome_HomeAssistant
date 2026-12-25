"""GoodHome thermostats: one per radiator, and one for the whole house."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import timedelta
import logging
from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    PRESET_AWAY,
    PRESET_COMFORT,
    PRESET_ECO,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import CALLBACK_TYPE, Event, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_platform
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_track_state_change_event,
)
from homeassistant.util import dt as dt_util

from .central import GoodHomeAccountEntity, async_on_every_radiator, online_radiators
from .const import (
    ABSENCE_MODES,
    DEBOUNCE_DELAY,
    DEFAULT_SHORT_ABSENCE,
    LONG_ABSENCE_MODE,
    SCHEDULE_TARGET_MODES,
    SHORT_ABSENCE_MODE,
)
from .entity import (
    GoodHomeConfirmMixin,
    GoodHomeEntity,
    as_bool,
    async_add_devices,
    climate_unique_id,
    cloud_time,
    cloud_time_attribute,
    in_absence,
    translated_error,
)
from .services import async_register_climate_services

_LOGGER = logging.getLogger(__name__)

# One command at a time per platform: the cloud serializes them anyway
PARALLEL_UPDATES = 1

PRESET_MANUAL = "manual"
PRESET_MODES = [PRESET_COMFORT, PRESET_ECO, PRESET_MANUAL, PRESET_AWAY]

# targetMode -> preset, as in ESPHome_GoodHome. Modes not listed (0, the
# short-lived "default", and modes nobody has decoded yet) show no preset.
PRESET_BY_TARGET_MODE: dict[Any, str] = {
    9: PRESET_COMFORT,  # Forced comfort
    60: PRESET_COMFORT,  # Schedule, comfort period
    4: PRESET_ECO,  # Schedule, energy-saving period at frost temperature
    10: PRESET_ECO,  # Forced eco
    30: PRESET_ECO,  # Eco after no presence
    61: PRESET_ECO,  # Schedule, eco period
    1: PRESET_MANUAL,  # Manual comfort
    2: PRESET_MANUAL,  # Manual eco
    3: PRESET_MANUAL,  # Manual frost protection
    8: PRESET_MANUAL,  # Override temperature
    70: PRESET_MANUAL,  # Manual (recent firmware)
    **dict.fromkeys(ABSENCE_MODES, PRESET_AWAY),
}

# Preset -> targetMode sent; the mode selector offers every mode
PRESET_TARGET_MODES = {
    PRESET_COMFORT: 9,  # Forced comfort (then back to the schedule)
    PRESET_ECO: 10,  # Forced eco (then back to the schedule)
    PRESET_MANUAL: 1,  # Manual comfort
}

# As in ESPHome_GoodHome: noprog (manual mode) picks between HEAT and AUTO,
# targetMode 3 (frost protection) is OFF, and targetMode 0 hands back to the schedule.
HVAC_PARAMETERS = {
    HVACMode.OFF: {"noprog": True, "targetMode": 3},  # Manual frost protection
    HVACMode.HEAT: {"noprog": True, "targetMode": 1},  # Manual comfort
    HVACMode.AUTO: {"noprog": False, "targetMode": 0},  # Back to the schedule
}



async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the platform (config entry); radiators added later appear on their own."""
    # The house thermostat drives the radiators' thermostats directly: through
    # the climate actions it would wait for itself (PARALLEL_UPDATES)
    thermostats: dict[str, GoodHomeClimate] = {}
    house = GoodHomeHouseClimate(entry, "house", thermostats)

    def build(coordinator, api, device):
        thermostats[device["id"]] = thermostat = GoodHomeClimate(coordinator, api, device)
        thermostat.on_added = house.async_thermostat_added
        return [thermostat]

    async_add_entities([house])
    async_add_devices(entry, async_add_entities, build)
    async_register_climate_services(entity_platform.async_get_current_platform())


class GoodHomeClimate(GoodHomeConfirmMixin, GoodHomeEntity, ClimateEntity):
    """Representation of a GoodHome Climate device."""

    _attr_translation_key = "thermostat"
    # Named after its radiator (the device), like Home Assistant's own climate entities
    _attr_has_entity_name = True
    _attr_name = None
    _controls_mode = True
    # Kept in the state (templates) but out of the history: the database
    # recorded these values, already available elsewhere, on every refresh.
    _unrecorded_attributes = frozenset({
        "humidity", "window_open", "occupancy", "duty_cycle", "eco_temperature",
        "comfort_temperature", "antifreeze_temperature", "override_temperature",
        "override_time", "holiday_timeout", "self_learning", "self_learning_improve", "self_learning_days",
        "firmware_version", "hardware_version", "code_name", "room_name",
        "window_timeout", "fault_system", "temperature_range", "temperature_color",
    })

    # Home Assistant 2026.11 renamed the temperature members to native_*, and
    # drops the old names in 2027.11. Both are set: a class that provides the
    # native names gets no deprecation warning, and older versions (down to the
    # minimum in hacs.json) only know the old names. Values are in °C either way.
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_hvac_modes = [HVACMode.AUTO, HVACMode.HEAT, HVACMode.OFF]
    _attr_preset_modes = PRESET_MODES
    _attr_min_temp = 7
    _attr_max_temp = 30
    _attr_target_temperature_step = 0.5

    def __init__(self, coordinator, api, device):
        """Initialize the climate device."""
        super().__init__(coordinator, device)
        self._api = api
        self._attr_unique_id = climate_unique_id(device["id"])
        self._debounce_task = None
        self._pending_temperature = None
        self._pending_hvac_mode = None
        self._pending_preset_mode = None
        # Tells the house thermostat this one is in Home Assistant
        self.on_added: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.on_added is not None:
            self.on_added()

    @property
    def native_current_temperature(self):
        """Return the current temperature."""
        device = self._get_device()
        if device and device.get("state"):
            return device["state"].get("currentTemp")
        return None

    current_temperature = native_current_temperature  # before HA 2026.11

    @property
    def current_humidity(self):
        """Return the current humidity."""
        device = self._get_device()
        if device and device.get("state"):
            humidity = device["state"].get("humidity")
            if humidity is not None:
                return humidity
        return None

    @property
    def native_target_temperature(self):
        """Return the temperature we try to reach."""
        # Show a pending temperature right away
        if self._pending_temperature is not None:
            return self._pending_temperature

        device = self._get_device()
        if device and device.get("state"):
            return device["state"].get("targetTemp")
        return None

    target_temperature = native_target_temperature  # before HA 2026.11

    @property
    def hvac_mode(self):
        """Return hvac operation ie. heat, cool mode."""
        # Show a pending mode right away
        if self._pending_hvac_mode is not None:
            return self._pending_hvac_mode

        return self._device_hvac_mode() or HVACMode.HEAT

    def _device_hvac_mode(self) -> HVACMode | None:
        """HVAC mode reported by the cloud, without the optimistic state."""
        device = self._get_device()
        if not device or not device.get("state"):
            return None
        state = device["state"]
        target_mode = state.get("targetMode")
        if target_mode == 3:  # Manual frost protection
            return HVACMode.OFF
        manual = as_bool(state.get("noprog"))
        if manual is None:
            manual = target_mode not in SCHEDULE_TARGET_MODES
        return HVACMode.HEAT if manual else HVACMode.AUTO

    @property
    def hvac_action(self) -> HVACAction | None:
        """Heating while the radiator draws power (duty cycle above 0)."""
        device = self._get_device()
        duty_cycle = (device.get("state") or {}).get("dutyCycle") if device else None
        if duty_cycle is None:
            return None
        if duty_cycle > 0:
            return HVACAction.HEATING
        return HVACAction.OFF if self.hvac_mode == HVACMode.OFF else HVACAction.IDLE

    @property
    def preset_mode(self):
        """Return the current preset mode."""
        # Show a pending preset right away
        if self._pending_preset_mode is not None:
            return self._pending_preset_mode

        device = self._get_device()
        state = (device or {}).get("state") or {}
        return PRESET_BY_TARGET_MODE.get(state.get("targetMode"))

    @property
    def extra_state_attributes(self):
        """Return extra state attributes."""
        device = self._get_device()
        if device and device.get("state"):
            state = device["state"]

            # Temperature range, for colouring
            target_temp = state.get("targetTemp")
            if target_temp is None:
                temp_range = None
                temp_color = None
            elif target_temp <= 12.5:
                temp_range = "cold"  # Blue
                temp_color = "#2196F3"
            elif target_temp <= 19.5:
                temp_range = "medium"  # Green
                temp_color = "#4CAF50"
            else:
                temp_range = "hot"  # Red/orange
                temp_color = "#FF5722"

            # Why the radiator is in eco
            target_mode = state.get("targetMode", 0)
            eco_reason = None
            if target_mode == 2:
                eco_reason = "manual"  # Manual eco
            elif target_mode == 30:
                eco_reason = "absence"  # Automatic eco after 20+ min without presence
            elif target_mode in (4, 61):
                eco_reason = "schedule"  # Energy-saving period of the schedule (frost or eco)

            return {
                "humidity": state.get("humidity"),
                "window_open": state.get("window", False),
                "occupancy": state.get("occupancyStatus", False),
                "duty_cycle": state.get("dutyCycle"),
                "eco_temperature": state.get("ecoTemp"),
                "comfort_temperature": state.get("comfTemp"),
                "antifreeze_temperature": state.get("antifTemp"),
                "override_temperature": state.get("overrideTemp"),
                # Cloud times are local time labelled UTC: shown with their real offset
                "override_time": cloud_time_attribute(state.get("overrideTime")),
                "holiday_timeout": cloud_time_attribute(state.get("holidayTimeout")),
                "self_learning": state.get("selfLearning"),
                "self_learning_improve": state.get("selfLearningImprove"),
                "self_learning_days": state.get("selfLearningCountDay"),
                "eco_reason": eco_reason,  # Why eco (manual/absence/schedule)
                "firmware_version": state.get("fwVer"),
                "hardware_version": state.get("HwVer"),
                "code_name": state.get("codeName"),
                "room_name": state.get("roomName"),
                "window_timeout": state.get("windowTimeOut"),
                "fault_system": state.get("faultSystem"),
                "temperature_range": temp_range,
                "temperature_color": temp_color,
            }
        return {}

    def _set_pending(self, temperature=None, hvac_mode=None, preset_mode=None):
        """Replace any pending optimistic state: the newest command wins."""
        self._pending_temperature = temperature
        self._pending_hvac_mode = hvac_mode
        self._pending_preset_mode = preset_mode

    def _target_mode_is(self, mode) -> bool:
        device = self._get_device()
        return bool(device and device.get("state") and device["state"].get("targetMode") == mode)

    async def async_set_temperature(self, **kwargs):
        """Set new target temperature with debounce."""
        # climate.set_temperature may also carry an hvac_mode: HA passes it
        # through as is, and it is up to the entity to apply it.
        hvac_mode = kwargs.get(ATTR_HVAC_MODE)
        if hvac_mode is not None:
            await self.async_set_hvac_mode(hvac_mode)
            if hvac_mode == HVACMode.OFF:
                return  # Frost protection: the radiator uses its own setpoint
        temperature = kwargs.get(ATTR_TEMPERATURE)
        if temperature is None:
            return

        # Cancel the previous command (pending debounce or confirmation).
        # The override (targetMode 8) also changes the mode shown elsewhere.
        serial = self._cancel_pending_commands()

        # Show the new value right away
        # (keeping the mode requested in the same call, if any)
        self._set_pending(
            temperature=temperature,
            hvac_mode=self._pending_hvac_mode if hvac_mode is not None else None,
        )
        self.async_write_ha_state()

        self._debounce_task = self.hass.async_create_background_task(
            self._debounced_set_temperature(serial, temperature),
            name=f"goodhome set temperature {self.entity_id}",
        )

    async def _debounced_set_temperature(self, serial: int, temperature) -> None:
        """Set temperature after debounce delay."""
        await asyncio.sleep(DEBOUNCE_DELAY)
        _LOGGER.debug("Setting temperature to %s after debounce", temperature)

        def check_temperature():
            device = self._get_device()
            if device and device.get("state"):
                current_target = device["state"].get("targetTemp")
                return current_target is not None and abs(current_target - temperature) < 0.1
            return False

        try:
            await self._async_send(
                serial,
                lambda: self._api.set_temperature(self._device_id, temperature),
                check_temperature,
                f"temperature {temperature}",
            )
        except HomeAssistantError as err:
            # The service call has already returned: all we can do is log
            _LOGGER.error("%s: %s", self.entity_id, err)

    async def _async_send(self, serial: int, send, check, description: str) -> None:
        """Send a command and confirm it in the background."""
        await self._async_send_and_confirm(serial, send, check, description, self._set_pending)

    def _cancel_pending_commands(self) -> int:
        """Replace whatever this thermostat was sending: returns the new command's serial."""
        if self._debounce_task is not None:
            self._debounce_task.cancel()
            self._debounce_task = None
        self._async_announce_mode_command()
        return self._async_start_command()

    def _async_drop_pending(self) -> None:
        # A temperature still waiting for its debounce would land after the
        # other entity's mode and undo it (it sends targetMode 8): drop it too.
        if self._debounce_task is not None:
            self._debounce_task.cancel()
            self._debounce_task = None
        self._set_pending()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode):
        """Set new target hvac mode."""
        parameters = HVAC_PARAMETERS.get(hvac_mode)
        if parameters is None:
            raise translated_error("unsupported_hvac_mode", invalid_request=True, hvac_mode=hvac_mode)

        # Optimistic state: show the new mode right away
        serial = self._cancel_pending_commands()
        self._set_pending(hvac_mode=hvac_mode)
        self.async_write_ha_state()

        await self._async_send(
            serial,
            lambda: self._api.set_parameters(self._device_id, parameters),
            lambda: self._device_hvac_mode() == hvac_mode,
            f"HVAC mode {hvac_mode}",
        )

    async def async_turn_on(self) -> None:
        """Turn on = back to the radiator's own schedule.

        HA's default would pick HEAT, i.e. manual comfort with no end time.
        """
        await self.async_set_hvac_mode(HVACMode.AUTO)

    async def async_turn_off(self) -> None:
        """Turn off = manual frost protection."""
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_set_preset_mode(self, preset_mode: str):
        """Set new preset mode."""
        if preset_mode == PRESET_AWAY:
            # An absence needs an end time, which a preset cannot carry: sending
            # the mode alone kept the radiator's old end, often long past.
            await self.async_set_short_absence(DEFAULT_SHORT_ABSENCE)
            return

        # HA only passes presets listed in preset_modes
        mode = PRESET_TARGET_MODES[preset_mode]

        # Optimistic state: show the new preset right away
        serial = self._cancel_pending_commands()
        self._set_pending(preset_mode=preset_mode)
        self.async_write_ha_state()

        await self._async_send(
            serial,
            lambda: self._api.set_mode(self._device_id, mode),
            lambda: self._target_mode_is(mode),
            f"preset {preset_mode}",
        )

    async def async_set_short_absence(self, duration: timedelta) -> None:
        """Short absence for a given time, then the radiator goes back to its mode."""
        await self._async_send_absence(
            SHORT_ABSENCE_MODE, "overrideTime", dt_util.utcnow() + duration, "short absence"
        )

    async def async_set_long_absence(self, until) -> None:
        """Long absence until a given time, then the radiator goes back to its mode."""
        await self._async_send_absence(LONG_ABSENCE_MODE, "holidayTimeout", until, "long absence")

    async def async_end_absence(self) -> None:
        """End a short or long absence: back to the schedule, as Auto does.

        A radiator that isn't in an absence is left alone, so the action can
        target every radiator without changing the others' modes.
        """
        # An absence just sent counts too: the cloud reports it up to 2
        # minutes later, and someone may already be back
        if not in_absence(self._get_device()) and self._pending_preset_mode != PRESET_AWAY:
            _LOGGER.debug("%s is not in an absence: nothing to end", self.entity_id)
            return

        # The preset that follows depends on the schedule's current period:
        # only the HVAC mode can be shown before the cloud reports it.
        serial = self._cancel_pending_commands()
        self._set_pending(hvac_mode=HVACMode.AUTO)
        self.async_write_ha_state()

        await self._async_send(
            serial,
            lambda: self._api.set_parameters(self._device_id, HVAC_PARAMETERS[HVACMode.AUTO]),
            lambda: not in_absence(self._get_device()),
            "end of absence",
        )

    async def _async_send_absence(self, mode: int, end_parameter: str, end, name: str) -> None:
        """Send an absence mode with its end time, in one request."""
        until = cloud_time(end)

        # Optimistic state: show the new preset right away
        serial = self._cancel_pending_commands()
        self._set_pending(preset_mode=PRESET_AWAY)
        self.async_write_ha_state()

        await self._async_send(
            serial,
            lambda: self._api.set_parameters(
                self._device_id, {end_parameter: until, "targetMode": mode}
            ),
            lambda: self._target_mode_is(mode),
            f"{name} until {until}",
        )

    async def async_will_remove_from_hass(self) -> None:
        if self._debounce_task is not None:
            self._debounce_task.cancel()
        await super().async_will_remove_from_hass()


class GoodHomeHouseClimate(GoodHomeAccountEntity, ClimateEntity):
    """One thermostat for the whole house: what it is set to, every radiator gets.

    Shows the radiators' average temperature, and their target and mode when
    they share one (the average target otherwise). Commands go to each
    radiator's thermostat, which shows the change at once and confirms it in
    the background: this thermostat follows them.
    """

    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_temperature_unit = UnitOfTemperature.CELSIUS  # before HA 2026.11
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE | ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
    )
    _attr_hvac_modes = [HVACMode.AUTO, HVACMode.HEAT, HVACMode.OFF]
    _attr_min_temp = 7
    _attr_max_temp = 30
    _attr_target_temperature_step = 0.5

    def __init__(self, entry, key: str, thermostats: dict[str, GoodHomeClimate]) -> None:
        super().__init__(entry, key)
        self._thermostats = thermostats
        self._tracked: list[str] = []
        self._untrack: CALLBACK_TYPE | None = None

    def _online_thermostats(self) -> list[GoodHomeClimate]:
        return [
            thermostat
            for device in online_radiators(self.coordinator)
            if (thermostat := self._thermostats.get(device["id"])) is not None and thermostat.hass is not None
        ]

    def _thermostats_or_raise(self) -> list[GoodHomeClimate]:
        thermostats = self._online_thermostats()
        if not thermostats:
            raise translated_error("thermostat_not_found")
        return thermostats

    @property
    def available(self) -> bool:
        return super().available and bool(self._online_thermostats())

    @property
    def native_current_temperature(self) -> float | None:
        temperatures = [
            temperature
            for thermostat in self._online_thermostats()
            if (temperature := thermostat.native_current_temperature) is not None
        ]
        return round(sum(temperatures) / len(temperatures), 1) if temperatures else None

    current_temperature = native_current_temperature  # before HA 2026.11

    @property
    def native_target_temperature(self) -> float | None:
        targets = [
            target
            for thermostat in self._online_thermostats()
            if (target := thermostat.native_target_temperature) is not None
        ]
        if not targets:
            return None
        # The shared target, or the average on the thermostat's half-degree steps
        return round(sum(targets) / len(targets) * 2) / 2

    target_temperature = native_target_temperature  # before HA 2026.11

    @property
    def hvac_mode(self) -> HVACMode | None:
        modes = {thermostat.hvac_mode for thermostat in self._online_thermostats()}
        return modes.pop() if len(modes) == 1 else None

    @property
    def hvac_action(self) -> HVACAction | None:
        actions = {thermostat.hvac_action for thermostat in self._online_thermostats()} - {None}
        if HVACAction.HEATING in actions:
            return HVACAction.HEATING
        if not actions:
            return None
        return HVACAction.OFF if actions == {HVACAction.OFF} else HVACAction.IDLE

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._async_track_thermostats()

    async def async_will_remove_from_hass(self) -> None:
        if self._untrack is not None:
            self._untrack()
            self._untrack = None
        # An entity id rename adds this entity again: it must subscribe again
        self._tracked = []
        await super().async_will_remove_from_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._async_track_thermostats()  # radiators added in the app
        super()._handle_coordinator_update()

    @callback
    def async_thermostat_added(self) -> None:
        """A radiator's thermostat is in Home Assistant: follow it, and show it."""
        if self.hass is not None:
            self._async_track_thermostats()
            self.async_write_ha_state()

    @callback
    def _async_track_thermostats(self) -> None:
        """Follow the radiators' thermostats, to show their changes at once."""
        entity_ids = sorted(t.entity_id for t in self._thermostats.values() if t.hass is not None)
        if entity_ids == self._tracked:
            return
        if self._untrack is not None:
            self._untrack()
        self._tracked = entity_ids
        self._untrack = async_track_state_change_event(self.hass, entity_ids, self._async_thermostat_changed)

    @callback
    def _async_thermostat_changed(self, _event: Event[EventStateChangedData]) -> None:
        self.async_write_ha_state()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Every radiator to this temperature now (an override, as on its own thermostat)."""
        await async_on_every_radiator(t.async_set_temperature(**kwargs) for t in self._thermostats_or_raise())

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await async_on_every_radiator(t.async_set_hvac_mode(hvac_mode) for t in self._thermostats_or_raise())

    async def async_turn_on(self) -> None:
        """Every radiator back on its schedule."""
        await self.async_set_hvac_mode(HVACMode.AUTO)

    async def async_turn_off(self) -> None:
        """Every radiator in frost protection."""
        await self.async_set_hvac_mode(HVACMode.OFF)

    # The GoodHome thermostat actions, for every radiator

    async def async_set_short_absence(self, duration: timedelta) -> None:
        await async_on_every_radiator(t.async_set_short_absence(duration) for t in self._thermostats_or_raise())

    async def async_set_long_absence(self, until) -> None:
        await async_on_every_radiator(t.async_set_long_absence(until) for t in self._thermostats_or_raise())

    async def async_end_absence(self) -> None:
        await async_on_every_radiator(t.async_end_absence() for t in self._thermostats_or_raise())
