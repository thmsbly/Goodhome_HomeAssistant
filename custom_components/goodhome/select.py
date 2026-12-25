"""GoodHome selects: the mode of a radiator, and of the whole house."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.climate import ATTR_HVAC_MODE, HVACMode
from homeassistant.components.select import SelectEntity
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .central import (
    HOUSE_MODE_AUTO,
    HOUSE_MODE_OPTIONS,
    HOUSE_MODES,
    GoodHomeAccountEntity,
    house_mode,
    online_radiators,
    radiator_entity_ids,
)
from .const import (
    DEFAULT_SHORT_ABSENCE,
    POLLING_INTERVAL,
    POLLING_MAX_ATTEMPTS,
    SCHEDULE_TARGET_MODES,
)
from .entity import (
    GoodHomeConfirmMixin,
    GoodHomeEntity,
    async_add_devices,
    cloud_time,
    read_cloud_time,
    translated_error,
)

_LOGGER = logging.getLogger(__name__)

# One command at a time per platform: the cloud serializes them anyway
PARALLEL_UPDATES = 1

# targetMode values, as in ESPHome_GoodHome. Keys are stable (automations)
# and translated via entity.select.target_mode.state in translations/*.json.
TARGET_MODES = {
    "default": 0,            # Temporary, back to the default mode
    "manual_comfort": 1,     # Manual, comfort temperature
    "manual_eco": 2,         # Manual, eco temperature
    "manual_frost": 3,       # Manual, frost protection temperature
    "auto_frost": 4,         # Schedule, energy-saving period at the frost protection temperature
    "long_absence": 5,       # Long absence (holidayTimeout)
    "override": 8,           # Manual, override temperature
    "forced_comfort": 9,     # Forced comfort (then back to auto)
    "forced_eco": 10,        # Forced eco (then back to auto)
    "short_absence": 12,     # Short absence (overrideTime)
    "eco_auto_absence": 30,  # Automatic eco after no presence is detected (20+ min)
    "auto_comfort": 60,      # Auto mode, presence period
    "auto_eco": 61,          # Auto mode, absence period
    "manual": 70,            # Manual (recent firmware)
}

# Set by the radiator itself: shown, but never sent. 30 follows the presence
# sensor; 4 is the schedule's energy-saving period at frost temperature.
# (61 can be sent: a live radiator applied it, about 100 s later.)
READ_ONLY_MODES = frozenset({"eco_auto_absence", "auto_frost"})

# auto_comfort and auto_eco put the radiator back on its schedule, and the
# schedule's current period decides what it reports: any schedule mode
# confirms them.
SCHEDULE_OPTIONS = frozenset({"auto_comfort", "auto_eco"})

# Manual modes: sent with noprog (manual), as the thermostat's Heat and Off do,
# so a radiator following its schedule leaves it.
MANUAL_OPTIONS = frozenset({"manual_comfort", "manual_eco", "manual_frost"})

# Reverse mapping, for reading
TARGET_MODES_REVERSE = {v: k for k, v in TARGET_MODES.items()}

# Options shown to the user (in a sensible order)
TARGET_MODE_OPTIONS = [
    "default",
    "manual_comfort",
    "manual_eco",
    "manual_frost",
    "manual",
    "override",
    "forced_comfort",
    "forced_eco",
    "eco_auto_absence",
    "auto_comfort",
    "auto_eco",
    "auto_frost",
    "short_absence",
    "long_absence",
]


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the platform (config entry); radiators added later appear on their own."""
    # The house mode drives the radiators' selectors directly: through the
    # select action it would wait for itself (one command at a time per platform)
    selectors: dict[str, GoodHomeTargetModeSelect] = {}

    def build(coordinator, api, device):
        selectors[device["id"]] = selector = GoodHomeTargetModeSelect(coordinator, api, device)
        return [selector]

    async_add_entities([GoodHomeHouseModeSelect(entry, "house_mode", selectors)])
    async_add_devices(entry, async_add_entities, build)


class GoodHomeTargetModeSelect(GoodHomeConfirmMixin, GoodHomeEntity, SelectEntity):
    """Representation of a GoodHome Target Mode Select."""

    _attr_has_entity_name = True
    _attr_translation_key = "target_mode"
    _controls_mode = True
    # Kept in the state (templates) but out of the history: the database
    # recorded these values, already available elsewhere, on every refresh.
    _unrecorded_attributes = frozenset({
        "target_temp", "eco_temp", "comfort_temp", "antifreeze_temp", "override_temp",
        "manual_mode", "self_learning", "occupancy_status",
    })

    def __init__(self, coordinator, api, device):
        """Initialize the select entity."""
        super().__init__(coordinator, device)
        self._api = api
        self._attr_unique_id = f"goodhome_target_mode_{device['id']}"
        self._attr_options = TARGET_MODE_OPTIONS
        self._optimistic_state = None

    @property
    def current_option(self):
        """Return the current selected option."""
        # Use the optimistic state while a command is pending
        if self._optimistic_state is not None:
            return self._optimistic_state

        # Otherwise, read the cloud state
        device = self._get_device()
        if device and device.get("state"):
            target_mode = device["state"].get("targetMode")
            # Unknown mode: report unknown rather than a made-up mode
            return TARGET_MODES_REVERSE.get(target_mode)
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        if option not in TARGET_MODES:
            raise translated_error("unknown_target_mode", invalid_request=True, option=option)
        if option in READ_ONLY_MODES:
            raise translated_error("read_only_target_mode", invalid_request=True, option=option)

        mode_value = TARGET_MODES[option]
        # An absence needs an end time: sent alone, the mode kept the radiator's
        # old end, often long past, and the absence ended at once.
        parameters: dict[str, Any] = {"targetMode": mode_value}
        if option in MANUAL_OPTIONS:
            parameters = {"noprog": True, "targetMode": mode_value}
        elif option == "short_absence":
            parameters = {
                "overrideTime": cloud_time(dt_util.utcnow() + DEFAULT_SHORT_ABSENCE),
                "targetMode": mode_value,
            }
        elif option == "long_absence":
            device = self._get_device() or {}
            end = read_cloud_time((device.get("state") or {}).get("holidayTimeout"))
            if end is None or end <= dt_util.utcnow():
                raise translated_error("long_absence_needs_end", invalid_request=True)

        # Optimistic state: show the change in the UI right away
        serial = self._async_start_command()
        self._async_announce_mode_command()
        self._optimistic_state = option
        self.async_write_ha_state()

        _LOGGER.debug("Setting target mode to %s (value: %s) for device %s", option, mode_value, self._device_id)

        expected = SCHEDULE_TARGET_MODES if option in SCHEDULE_OPTIONS else {mode_value}

        def check():
            device = self._get_device()
            return bool(device and device.get("state") and device["state"].get("targetMode") in expected)

        await self._async_send_and_confirm(
            serial,
            lambda: self._api.set_parameters(self._device_id, parameters),
            check,
            f"target mode {option}",
            self._clear_optimistic_state,
        )

    def _clear_optimistic_state(self):
        self._optimistic_state = None

    _async_drop_pending = _clear_optimistic_state

    @property
    def extra_state_attributes(self):
        """Return extra state attributes."""
        device = self._get_device()
        if device and device.get("state"):
            state = device["state"]
            target_mode = state.get("targetMode")

            return {
                "target_mode_value": target_mode,
                "target_temp": state.get("targetTemp"),
                "eco_temp": state.get("ecoTemp"),
                "comfort_temp": state.get("comfTemp"),
                "antifreeze_temp": state.get("antifTemp"),
                "override_temp": state.get("overrideTemp"),
                "manual_mode": state.get("noprog"),
                "self_learning": state.get("selfLearning"),
                "occupancy_status": state.get("occupancyStatus"),
            }
        return {}


class GoodHomeHouseModeSelect(GoodHomeAccountEntity, SelectEntity):
    """One mode for every radiator: Auto (each follows its schedule) or a manual mode.

    Shows the mode the radiators share, or unknown when they differ (an
    absence, a forced mode...). Commands go through each radiator's own
    entities, which show the change at once and confirm it in the background.
    """

    _attr_options = HOUSE_MODES

    def __init__(self, entry, key: str, selectors: dict[str, GoodHomeTargetModeSelect]) -> None:
        super().__init__(entry, key)
        self._selectors = selectors
        self._optimistic_option: str | None = None
        self._cancel_clear: CALLBACK_TYPE | None = None

    def _reported_option(self) -> str | None:
        modes = {house_mode(device) for device in online_radiators(self.coordinator)}
        return modes.pop() if len(modes) == 1 else None

    @property
    def current_option(self) -> str | None:
        if self._optimistic_option is not None:
            return self._optimistic_option
        return self._reported_option()

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._optimistic_option is not None and self._reported_option() == self._optimistic_option:
            self._clear_optimistic_option()
        super()._handle_coordinator_update()

    @callback
    def _clear_optimistic_option(self, _now=None) -> None:
        if self._cancel_clear is not None:
            self._cancel_clear()
            self._cancel_clear = None
        self._optimistic_option = None

    async def async_select_option(self, option: str) -> None:
        radiators = online_radiators(self.coordinator)
        if option == HOUSE_MODE_AUTO:
            entity_ids = radiator_entity_ids(self.hass, radiators)
            selectors = []
        else:
            selectors = [
                selector
                for device in radiators
                if (selector := self._selectors.get(device["id"])) is not None and selector.hass is not None
            ]
            if not selectors:
                raise translated_error("thermostat_not_found")

        # Shown at once; the radiators report the change within about 2 minutes
        self._clear_optimistic_option()
        self._optimistic_option = option
        self._cancel_clear = async_call_later(
            self.hass, (POLLING_MAX_ATTEMPTS + 1) * POLLING_INTERVAL, self._async_give_up
        )
        self.async_write_ha_state()
        try:
            if option == HOUSE_MODE_AUTO:
                # The thermostat's Auto: back to the schedule, ending any absence
                await self.hass.services.async_call(
                    "climate", "set_hvac_mode",
                    {ATTR_ENTITY_ID: entity_ids, ATTR_HVAC_MODE: HVACMode.AUTO},
                    blocking=True,
                )
            else:
                await self._async_select_on_radiators(selectors, HOUSE_MODE_OPTIONS[option])
        except HomeAssistantError:
            self._clear_optimistic_option()
            self.async_write_ha_state()
            raise

    @staticmethod
    async def _async_select_on_radiators(selectors: list[GoodHomeTargetModeSelect], option: str) -> None:
        """Every radiator gets the command, even after one fails; then the first error is raised."""
        errors = [
            result
            for result in await asyncio.gather(
                *(selector.async_select_option(option) for selector in selectors), return_exceptions=True
            )
            if isinstance(result, BaseException)
        ]
        if errors:
            raise errors[0]

    @callback
    def _async_give_up(self, _now) -> None:
        """Not reported in time: show what the radiators report."""
        self._cancel_clear = None
        self._clear_optimistic_option()
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        self._clear_optimistic_option()
        await super().async_will_remove_from_hass()
