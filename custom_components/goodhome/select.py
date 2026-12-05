"""Support for GoodHome Select entities."""
import logging

from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import HomeAssistantError

from homeassistant.util import dt as dt_util

from .const import DEFAULT_SHORT_ABSENCE, DOMAIN, SCHEDULE_TARGET_MODES
from .entity import (
    GoodHomeConfirmMixin,
    GoodHomeEntity,
    async_add_devices,
    cloud_time,
    read_cloud_time,
)

_LOGGER = logging.getLogger(__name__)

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

def _entities(coordinator, api, device):
    return [GoodHomeTargetModeSelect(coordinator, api, device)]


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the platform (config entry); radiators added later appear on their own."""
    coordinator, api = entry.runtime_data.coordinator, entry.runtime_data.api
    async_add_devices(
        entry, coordinator, async_add_entities, lambda device: _entities(coordinator, api, device)
    )


class GoodHomeTargetModeSelect(GoodHomeConfirmMixin, GoodHomeEntity, SelectEntity):
    """Representation of a GoodHome Target Mode Select."""
    
    _attr_icon = "mdi:target"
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
            raise HomeAssistantError(f"Unknown GoodHome target mode: {option}")
        if option in READ_ONLY_MODES:
            raise HomeAssistantError(
                f"GoodHome target mode {option} is set by the radiator itself and cannot be selected; "
                "use default to go back to the schedule"
            )

        mode_value = TARGET_MODES[option]
        # An absence needs an end time: sent alone, the mode kept the radiator's
        # old end, often long past, and the absence ended at once.
        parameters = {"targetMode": mode_value}
        if option == "short_absence":
            parameters = {
                "overrideTime": cloud_time(dt_util.utcnow() + DEFAULT_SHORT_ABSENCE),
                "targetMode": mode_value,
            }
        elif option == "long_absence":
            device = self._get_device() or {}
            end = read_cloud_time((device.get("state") or {}).get("holidayTimeout"))
            if end is None or end <= dt_util.utcnow():
                raise HomeAssistantError(
                    "A long absence needs an end date: use the goodhome.set_long_absence action"
                )

        # Optimistic state: show the change in the UI right away
        self._async_cancel_confirmation()
        self._async_announce_mode_command()
        self._optimistic_state = option
        self.async_write_ha_state()

        _LOGGER.debug("Setting target mode to %s (value: %s) for device %s", option, mode_value, self._device_id)

        if len(parameters) == 1:
            success = await self._api.set_parameter(self._device_id, "targetMode", mode_value)
        else:
            success = await self._api.set_parameters(self._device_id, parameters)
        if not success:
            self._optimistic_state = None
            self.async_write_ha_state()
            raise HomeAssistantError(f"GoodHome did not accept target mode {option}")

        expected = SCHEDULE_TARGET_MODES if option in SCHEDULE_OPTIONS else {mode_value}

        def check():
            device = self._get_device()
            return bool(device and device.get("state") and device["state"].get("targetMode") in expected)

        self._async_confirm_in_background(
            check, f"{self.entity_id} -> {option}", self._clear_optimistic_state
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
