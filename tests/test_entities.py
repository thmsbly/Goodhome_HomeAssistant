"""Tests for the entities, driven through Home Assistant service calls."""
from __future__ import annotations

import asyncio
from datetime import UTC
import json
from pathlib import Path

from homeassistant.components.climate import HVACMode
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from custom_components.goodhome.climate import GoodHomeClimate
from custom_components.goodhome.goodhome_api import GoodHomeConnectionError
from custom_components.goodhome.select import (
    TARGET_MODE_OPTIONS,
    TARGET_MODES,
    TARGET_MODES_REVERSE,
)

from .conftest import DOMAIN, FakeGoodHomeAPI, setup_entry

COMPONENT = Path(__file__).parent.parent / "custom_components" / "goodhome"


def entity_id(hass: HomeAssistant, platform: str, unique_id: str) -> str:
    found = er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)
    assert found, unique_id
    return found


async def call(hass: HomeAssistant, domain: str, service: str, target: str, **data) -> None:
    await hass.services.async_call(domain, service, {ATTR_ENTITY_ID: target, **data}, blocking=True)


@pytest.fixture
async def loaded(hass: HomeAssistant, mock_api: FakeGoodHomeAPI, config_entry: MockConfigEntry, no_delays):
    await setup_entry(hass, config_entry)
    return mock_api


# ---------------------------------------------------------------- climate


async def test_climate_set_temperature(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    await call(hass, "climate", "set_temperature", climate, temperature=21.5)
    # Shown at once, sent after the debounce
    assert hass.states.get(climate).attributes["temperature"] == 21.5

    await hass.async_block_till_done(wait_background_tasks=True)
    loaded.set_temperature.assert_called_once_with("d1", 21.5)


async def test_climate_hvac_and_presets(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")

    await call(hass, "climate", "set_hvac_mode", climate, hvac_mode=HVACMode.OFF)
    loaded.set_parameters.assert_called_with("d1", {"noprog": True, "targetMode": 3})
    assert hass.states.get(climate).state == HVACMode.OFF

    await call(hass, "climate", "set_preset_mode", climate, preset_mode="eco")
    loaded.set_mode.assert_called_with("d1", 10)
    assert hass.states.get(climate).attributes["preset_mode"] == "eco"
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_climate_set_temperature_with_hvac_mode(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    """climate.set_temperature may carry an hvac_mode: HA leaves it to us."""
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    await call(hass, "climate", "set_temperature", climate, temperature=21, hvac_mode=HVACMode.AUTO)
    loaded.set_parameters.assert_called_once_with("d1", {"noprog": False, "targetMode": 0})
    state = hass.states.get(climate)
    assert (state.state, state.attributes["temperature"]) == (HVACMode.AUTO, 21)

    await hass.async_block_till_done(wait_background_tasks=True)
    loaded.set_temperature.assert_called_once_with("d1", 21)


async def test_climate_set_temperature_with_off_only_turns_off(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    await call(hass, "climate", "set_temperature", climate, temperature=21, hvac_mode=HVACMode.OFF)
    loaded.set_parameters.assert_called_once_with("d1", {"noprog": True, "targetMode": 3})
    await hass.async_block_till_done(wait_background_tasks=True)
    loaded.set_temperature.assert_not_called()


async def test_climate_turn_on_and_off(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    """Off is frost protection; on hands control back to the schedule."""
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    await call(hass, "climate", "turn_off", climate)
    loaded.set_parameters.assert_called_with("d1", {"noprog": True, "targetMode": 3})
    await call(hass, "climate", "turn_on", climate)
    loaded.set_parameters.assert_called_with("d1", {"noprog": False, "targetMode": 0})
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_climate_failed_command_raises(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    loaded.set_parameters.side_effect = GoodHomeConnectionError("HTTP 500")
    with pytest.raises(HomeAssistantError):
        await call(hass, "climate", "set_hvac_mode", climate, hvac_mode=HVACMode.OFF)
    assert hass.states.get(climate).state == HVACMode.HEAT  # optimistic state dropped


@pytest.mark.parametrize(
    ("old", "native"),
    [
        ("_attr_temperature_unit", "_attr_native_temperature_unit"),
        ("current_temperature", "native_current_temperature"),
        ("target_temperature", "native_target_temperature"),
    ],
)
def test_climate_provides_native_and_old_temperature_members(old, native) -> None:
    """HA 2026.11+ warns about a class that provides only the old name (gone in
    2027.11); older HA only reads the old name. The class itself must define both:
    HA keeps quiet when the class providing the member also provides the native name."""
    members = vars(GoodHomeClimate)
    assert old in members and native in members
    if not old.startswith("_attr_"):
        # The same property under both names (HA wraps _attr_ members itself)
        assert members[old] is members[native]


async def test_climate_temperatures_in_celsius(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    state = hass.states.get(climate)
    assert state.attributes["current_temperature"] == 19.5
    assert state.attributes["temperature"] == 20.0
    assert hass.config.units.temperature_unit == "°C"


async def test_climate_short_absence_for_a_duration(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    from datetime import datetime, timedelta

    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    before = datetime.now(UTC)

    def apply(device_id, parameters):
        loaded.devices[0]["state"].update(parameters)
        return True

    loaded.set_parameters.side_effect = apply
    await call(hass, DOMAIN, "set_short_absence", climate, duration={"hours": 8})

    loaded.set_parameters.assert_called_once()
    device_id, parameters = loaded.set_parameters.call_args.args
    assert device_id == "d1"
    assert parameters["targetMode"] == 12
    until = parameters["overrideTime"]
    assert until.endswith(".000Z")  # same format as the cloud
    end = datetime.strptime(until, "%Y-%m-%dT%H:%M:%S.000Z").replace(tzinfo=UTC)
    assert timedelta(hours=8) - timedelta(seconds=1) <= end - before <= timedelta(hours=8, minutes=1)
    assert hass.states.get(climate).attributes["preset_mode"] == "away"

    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get(climate)
    assert state.attributes["preset_mode"] == "away"  # confirmed by the cloud
    from custom_components.goodhome.entity import cloud_time_attribute

    assert state.attributes["override_time"] == cloud_time_attribute(until)  # with its offset


@pytest.mark.parametrize(
    "duration", [{"seconds": 30}, {"minutes": 59}, {"days": 3, "minutes": 1}, {"days": 8}, {"hours": 0}]
)
async def test_climate_short_absence_rejects_out_of_range(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, duration
) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    with pytest.raises((vol.Invalid, HomeAssistantError)):
        await call(hass, DOMAIN, "set_short_absence", climate, duration=duration)
    loaded.set_parameters.assert_not_called()


def _sent_end(loaded: FakeGoodHomeAPI, key: str):
    from datetime import datetime

    _, parameters = loaded.set_parameters.call_args.args
    return datetime.strptime(parameters[key], "%Y-%m-%dT%H:%M:%S.000Z").replace(tzinfo=UTC)


@pytest.mark.parametrize("duration", [{"hours": 1}, {"days": 3}])
async def test_climate_short_absence_limits_match_the_app(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, duration
) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    await call(hass, DOMAIN, "set_short_absence", climate, duration=duration)
    loaded.set_parameters.assert_called_once()
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_climate_away_preset_is_an_8_hour_short_absence(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    before = dt_util.utcnow()
    await call(hass, "climate", "set_preset_mode", climate, preset_mode="away")
    _, parameters = loaded.set_parameters.call_args.args
    assert parameters["targetMode"] == 12
    assert timedelta(hours=8) - timedelta(seconds=1) <= _sent_end(loaded, "overrideTime") - before <= timedelta(hours=8, minutes=1)
    loaded.set_mode.assert_not_called()  # never mode 5 without an end date
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_climate_long_absence_until_a_date(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    end_local = (dt_util.now() + timedelta(days=10)).replace(hour=18, minute=0, second=0, microsecond=0)
    # Without a time zone: Home Assistant's
    await call(hass, DOMAIN, "set_long_absence", climate, until=end_local.strftime("%Y-%m-%d %H:%M:%S"))

    _, parameters = loaded.set_parameters.call_args.args
    assert parameters["targetMode"] == 5
    assert _sent_end(loaded, "holidayTimeout") == dt_util.as_utc(end_local)
    assert hass.states.get(climate).attributes["preset_mode"] == "away"
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("days", [-1, 400])
async def test_climate_long_absence_rejects_past_or_far_dates(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, days
) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    with pytest.raises((vol.Invalid, HomeAssistantError)):
        await call(hass, DOMAIN, "set_long_absence", climate, until=(dt_util.now() + timedelta(days=days)).isoformat())
    loaded.set_parameters.assert_not_called()


async def test_select_short_absence_lasts_8_hours(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    select = entity_id(hass, "select", "goodhome_target_mode_d1")
    before = dt_util.utcnow()
    await call(hass, "select", "select_option", select, option="short_absence")
    _, parameters = loaded.set_parameters.call_args.args
    assert parameters["targetMode"] == 12
    assert timedelta(hours=8) - timedelta(seconds=1) <= _sent_end(loaded, "overrideTime") - before <= timedelta(hours=8, minutes=1)
    loaded.set_parameter.assert_not_called()
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_select_long_absence_needs_a_future_end(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    select = entity_id(hass, "select", "goodhome_target_mode_d1")
    state = loaded.devices[0]["state"]

    state["holidayTimeout"] = "2026-11-20T19:25:30.000Z"  # long past, as on live radiators
    await refresh(hass)
    with pytest.raises(HomeAssistantError, match="set_long_absence"):
        await call(hass, "select", "select_option", select, option="long_absence")
    loaded.set_parameters.assert_not_called()
    assert hass.states.get(select).state == "forced_comfort"

    # The cloud reports local time labelled "Z"
    future = (dt_util.now() + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    state["holidayTimeout"] = future
    await refresh(hass)
    await call(hass, "select", "select_option", select, option="long_absence")
    loaded.set_parameters.assert_called_once_with("d1", {"targetMode": 5})
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_cloud_times_are_local_labelled_utc(hass: HomeAssistant) -> None:
    """Sent until 19:20Z, a Paris radiator reported 20:20Z: local time, labelled UTC."""
    from datetime import datetime

    from custom_components.goodhome.entity import cloud_time, read_cloud_time

    await hass.config.async_set_time_zone("Europe/Paris")
    sent = datetime(2026, 12, 5, 19, 20, 16, tzinfo=UTC)
    assert cloud_time(sent) == "2026-12-05T19:20:16.000Z"
    assert read_cloud_time("2026-12-05T20:20:16.000Z") == sent
    assert read_cloud_time("1970-01-01T00:00:00.000Z") is not None
    assert read_cloud_time(None) is None
    assert read_cloud_time("garbage") is None


async def test_absence_end_times_shown_with_their_real_offset(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    """The cloud sends local time labelled UTC; HA shows it with the real offset."""
    await hass.config.async_set_time_zone("Europe/Paris")
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    end_sensor = entity_id(hass, "sensor", "goodhome_d1_absence_end")
    state = loaded.devices[0]["state"]

    # Not in an absence; end times never set (1970)
    state.update(overrideTime="1970-01-01T00:00:00.000Z", holidayTimeout="1970-01-01T00:00:00.000Z")
    await refresh(hass)
    assert hass.states.get(climate).attributes["override_time"] is None
    assert hass.states.get(climate).attributes["holiday_timeout"] is None
    assert hass.states.get(end_sensor).state == "unknown"

    # Short absence: values seen on a live Paris radiator
    state.update(targetMode=12, overrideTime="2026-12-05T20:20:16.000Z", holidayTimeout="2026-12-06T01:00:00.000Z")
    await refresh(hass)
    attrs = hass.states.get(climate).attributes
    assert attrs["override_time"] == "2026-12-05T20:20:16+01:00"
    assert attrs["holiday_timeout"] == "2026-12-06T01:00:00+01:00"
    assert hass.states.get(end_sensor).state == "2026-12-05T19:20:16+00:00"
    assert hass.states.get(end_sensor).attributes["device_class"] == "timestamp"

    # Long absence: the end is holidayTimeout
    state["targetMode"] = 5
    await refresh(hass)
    assert hass.states.get(end_sensor).state == "2026-12-06T00:00:00+00:00"

    # Back on the schedule: no absence
    state["targetMode"] = 61
    await refresh(hass)
    assert hass.states.get(end_sensor).state == "unknown"


async def test_climate_short_absence_refused_by_cloud(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    loaded.set_parameters.side_effect = GoodHomeConnectionError("HTTP 500")
    with pytest.raises(HomeAssistantError):
        await call(hass, DOMAIN, "set_short_absence", climate, duration="08:00:00")
    assert hass.states.get(climate).attributes["preset_mode"] == "comfort"  # targetMode 9


async def test_climate_eco_after_absence_is_eco_preset(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    loaded.devices[0]["state"]["targetMode"] = 30
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.coordinator.async_refresh()
    state = hass.states.get(climate)
    assert state.attributes["preset_mode"] == "eco"
    assert state.attributes["eco_reason"] == "absence"


async def test_climate_schedule_frost_is_auto_eco(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    """targetMode 4: the schedule's energy-saving period at the frost temperature."""
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    loaded.devices[0]["state"].update(targetMode=4, targetTemp=7, noprog=False)
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.coordinator.async_refresh()
    state = hass.states.get(climate)
    assert state.state == HVACMode.AUTO
    assert state.attributes["preset_mode"] == "eco"
    assert state.attributes["eco_reason"] == "schedule"


async def refresh(hass: HomeAssistant) -> None:
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.coordinator.async_refresh()


async def test_climate_auto_returns_to_the_schedule(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    assert HVACMode.AUTO in hass.states.get(climate).attributes["hvac_modes"]

    def apply(device_id, parameters):
        loaded.devices[0]["state"].update(parameters)
        loaded.devices[0]["state"]["targetMode"] = 61  # the radiator goes back to its schedule
        return True

    loaded.set_parameters.side_effect = apply
    await call(hass, "climate", "set_hvac_mode", climate, hvac_mode=HVACMode.AUTO)
    loaded.set_parameters.assert_called_once_with("d1", {"noprog": False, "targetMode": 0})
    assert hass.states.get(climate).state == HVACMode.AUTO

    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(climate).state == HVACMode.AUTO  # confirmed by the cloud


@pytest.mark.parametrize(
    ("noprog", "target_mode", "expected"),
    [
        (False, 61, HVACMode.AUTO),  # schedule, eco period
        (False, 0, HVACMode.AUTO),  # just went back to the schedule
        ("0", 60, HVACMode.AUTO),
        (True, 1, HVACMode.HEAT),
        ("1", 9, HVACMode.HEAT),
        (False, 3, HVACMode.OFF),  # frost protection, whatever noprog says
        (None, 60, HVACMode.AUTO),  # without noprog: inferred from the mode
        (None, 4, HVACMode.AUTO),  # schedule, energy-saving period at frost temperature
        (None, 9, HVACMode.HEAT),
        (None, 0, HVACMode.HEAT),  # 0 is no longer taken for OFF
    ],
)
async def test_climate_hvac_mode_from_the_cloud(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, noprog, target_mode, expected
) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    state = loaded.devices[0]["state"]
    state["targetMode"] = target_mode
    if noprog is None:
        state.pop("noprog", None)
    else:
        state["noprog"] = noprog
    await refresh(hass)
    assert hass.states.get(climate).state == expected


@pytest.mark.parametrize(
    ("duty_cycle", "target_mode", "expected"),
    [(50, 9, "heating"), (0, 9, "idle"), (0, 3, "off"), (30, 3, "heating"), (None, 9, None)],
)
async def test_climate_shows_heating_or_idle(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, duty_cycle, target_mode, expected
) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    loaded.devices[0]["state"].update(dutyCycle=duty_cycle, targetMode=target_mode)
    await refresh(hass)
    assert hass.states.get(climate).attributes.get("hvac_action") == expected


# ---------------------------------------------------------------- switch


async def test_switch_on_is_confirmed(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    switch = entity_id(hass, "switch", "goodhome_d1_window")

    def apply(device_id, name, value):
        loaded.devices[0]["state"][name] = value
        return True

    loaded.set_parameter.side_effect = apply
    await call(hass, "switch", "turn_on", switch)
    assert hass.states.get(switch).state == "on"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(switch).state == "on"  # confirmed by the cloud
    loaded.set_parameter.assert_called_once_with("d1", "window", True)


async def test_switch_failed_command_raises(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    switch = entity_id(hass, "switch", "goodhome_d1_window")
    loaded.set_parameter.side_effect = GoodHomeConnectionError("HTTP 500")
    with pytest.raises(HomeAssistantError):
        await call(hass, "switch", "turn_on", switch)
    assert hass.states.get(switch).state == "off"


# ---------------------------------------------------------------- select


async def test_select_uses_stable_keys(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    select = entity_id(hass, "select", "goodhome_target_mode_d1")
    state = hass.states.get(select)
    assert state.state == "forced_comfort"  # targetMode 9
    assert state.attributes["options"] == TARGET_MODE_OPTIONS

    await call(hass, "select", "select_option", select, option="forced_eco")
    loaded.set_parameters.assert_called_with("d1", {"targetMode": 10})
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_select_rejects_old_french_labels(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    select = entity_id(hass, "select", "goodhome_target_mode_d1")
    with pytest.raises((vol.Invalid, HomeAssistantError)):
        await call(hass, "select", "select_option", select, option="Forcé Confort")
    loaded.set_parameters.assert_not_called()


@pytest.mark.parametrize(
    ("option", "value"),
    [("auto_frost", 4), ("eco_auto_absence", 30)],
)
async def test_select_shows_radiator_modes_but_does_not_send_them(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, option, value
) -> None:
    """Modes the radiator sets itself: shown, but GoodHome ignores them when sent."""
    select = entity_id(hass, "select", "goodhome_target_mode_d1")
    loaded.devices[0]["state"]["targetMode"] = value
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.coordinator.async_refresh()
    assert hass.states.get(select).state == option

    loaded.devices[0]["state"]["targetMode"] = 9
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.coordinator.async_refresh()
    with pytest.raises(HomeAssistantError):
        await call(hass, "select", "select_option", select, option=option)
    loaded.set_parameters.assert_not_called()
    assert hass.states.get(select).state == "forced_comfort"


@pytest.mark.parametrize(("option", "value"), [("auto_comfort", 60), ("auto_eco", 61)])
async def test_select_sends_schedule_modes(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, option, value
) -> None:
    """A live radiator applied 61, about 100 s after the command."""
    select = entity_id(hass, "select", "goodhome_target_mode_d1")
    await call(hass, "select", "select_option", select, option=option)
    loaded.set_parameters.assert_called_once_with("d1", {"targetMode": value})
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("option", "reported", "confirmed"),
    [
        ("auto_comfort", 61, True),  # live: 60 sent in an eco period, the radiator reported 61
        ("auto_eco", 60, True),
        ("auto_comfort", 4, True),
        ("auto_comfort", 5, False),  # still in its absence
        ("manual_eco", 61, False),
    ],
)
async def test_select_schedule_mode_confirmed_by_any_schedule_period(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, caplog, option, reported, confirmed
) -> None:
    select = entity_id(hass, "select", "goodhome_target_mode_d1")
    state = loaded.devices[0]["state"]
    state["targetMode"] = 5
    await refresh(hass)

    def apply(device_id, parameters):
        state["targetMode"] = reported
        return True

    loaded.set_parameters.side_effect = apply
    await call(hass, "select", "select_option", select, option=option)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert ("not confirmed" in caplog.text) is not confirmed
    assert hass.states.get(select).state == TARGET_MODES_REVERSE[reported]


def test_confirmation_waits_for_a_slow_cloud() -> None:
    """Live radiators took 96-108 s to report a command: wait longer than that."""
    from custom_components.goodhome.const import POLLING_INTERVAL, POLLING_MAX_ATTEMPTS

    assert POLLING_INTERVAL * POLLING_MAX_ATTEMPTS >= 150
    assert POLLING_INTERVAL >= 10  # HA does not refresh more often on request


async def test_select_unknown_mode_is_unknown(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    select = entity_id(hass, "select", "goodhome_target_mode_d1")
    loaded.devices[0]["state"]["targetMode"] = 99
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.coordinator.async_refresh()
    assert hass.states.get(select).state == "unknown"


@pytest.mark.parametrize("path", ["strings.json", "translations/en.json", "translations/fr.json"])
def test_every_mode_is_translated(path) -> None:
    strings = json.loads((COMPONENT / path).read_text(encoding="utf-8"))
    translated = set(strings["entity"]["select"]["target_mode"]["state"])
    assert translated == set(TARGET_MODES) == set(TARGET_MODE_OPTIONS)


# ---------------------------------------------------------------- number


async def test_number_sets_setpoint(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    number = entity_id(hass, "number", "goodhome_d1_ecoTemp")
    await call(hass, "number", "set_value", number, value=18)
    assert float(hass.states.get(number).state) == 18.0
    loaded.set_setpoint.assert_called_once_with("d1", "ecoTemp", 18.0)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(("value", "sent"), [(19.3, 19.5), (19.2, 19.0), (19.75, 20.0)])
async def test_number_snaps_to_the_half_degree(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, value, sent
) -> None:
    """HA checks min/max, not the step: an off-step value is never confirmed."""
    number = entity_id(hass, "number", "goodhome_d1_ecoTemp")

    def apply(device_id, parameter, temperature):
        loaded.devices[0]["state"][parameter] = round(float(temperature), 1)
        return True

    loaded.set_setpoint.side_effect = apply
    await call(hass, "number", "set_value", number, value=value)
    loaded.set_setpoint.assert_called_once_with("d1", "ecoTemp", sent)
    assert float(hass.states.get(number).state) == sent
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(hass.states.get(number).state) == sent


# ---------------------------------------------------------------- power sensor


async def test_power_from_model_and_override(
    hass: HomeAssistant, mock_api: FakeGoodHomeAPI, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(config_entry, options={"power_overrides": {"d2": 2000}})
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    salon = entity_id(hass, "sensor", "goodhome_d1_power_consumption")
    bureau = entity_id(hass, "sensor", "goodhome_d2_power_consumption")
    assert float(hass.states.get(salon).state) == 900.0  # 50 % of 1800 W read from DLRIRFH1800
    assert float(hass.states.get(bureau).state) == 400.0  # 20 % of the 2000 W override

    # The device information sensor is disabled on new installs: enable it
    info_id = entity_id(hass, "sensor", "goodhome_d2_device_info")
    assert hass.states.get(info_id) is None
    er.async_get(hass).async_update_entity(info_id, disabled_by=None)
    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    info = hass.states.get(info_id)
    assert info.attributes["power_watts"] == 2000
    assert info.attributes["power_source"] == "options"


async def test_power_unknown_without_model_or_override(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    """GHRAD has no wattage in its name: unknown, not a false 0 W."""
    bureau = entity_id(hass, "sensor", "goodhome_d2_power_consumption")
    assert hass.states.get(bureau).state == "unknown"


async def test_problem_sensor_ignores_null_fault(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    problem = entity_id(hass, "binary_sensor", "goodhome_d1_problem")
    loaded.devices[0]["state"]["faultSystem"] = None
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.coordinator.async_refresh()
    assert hass.states.get(problem).state == "off"
    loaded.devices[0]["state"]["faultSystem"] = 4
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.coordinator.async_refresh()
    assert hass.states.get(problem).state == "on"


# ---------------------------------------------------------------- recorder and device page

# The only attributes still recorded in history (not available elsewhere)
RECORDED = {"eco_reason", "target_mode_value", "fault_code"}


async def test_extra_attributes_stay_out_of_the_history(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    registry = er.async_get(hass)
    checked = 0
    for entry in registry.entities.values():
        if entry.platform != DOMAIN or entry.disabled:
            continue
        entity = hass.data[entry.domain].get_entity(entry.entity_id)
        extra = set(entity.extra_state_attributes or {})
        assert extra - entity._unrecorded_attributes <= RECORDED, entry.entity_id
        checked += 1
    assert checked > 20


async def test_entity_categories(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    registry = er.async_get(hass)

    def category(platform, unique_id):
        return registry.async_get(entity_id(hass, platform, unique_id)).entity_category

    assert category("switch", "goodhome_d1_window") == "config"
    assert category("number", "goodhome_d1_ecoTemp") == "config"
    assert category("binary_sensor", "goodhome_d1_problem") == "diagnostic"
    assert category("sensor", "goodhome_d1_self_learning_days") == "diagnostic"
    assert category("climate", "goodhome_climate_d1") is None
    assert category("select", "goodhome_target_mode_d1") is None


async def test_setpoint_sensors_duplicate_numbers_and_start_disabled(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    entry = er.async_get(hass).async_get(entity_id(hass, "sensor", "goodhome_d1_eco_temp"))
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION


@pytest.mark.parametrize("path", ["strings.json", "translations/en.json", "translations/fr.json"])
def test_every_preset_is_translated(path) -> None:
    from custom_components.goodhome.climate import PRESET_MODES

    strings = json.loads((COMPONENT / path).read_text(encoding="utf-8"))
    presets = strings["entity"]["climate"]["thermostat"]["state_attributes"]["preset_mode"]["state"]
    assert set(presets) == set(PRESET_MODES)


async def test_offline_radiator_makes_its_entities_unavailable(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    """The select used to stay available when its radiator went offline."""
    loaded.devices[0]["connected"] = False
    await refresh(hass)
    registry = er.async_get(hass)
    for entry in registry.entities.values():
        if entry.platform != DOMAIN or entry.disabled or "_d1" not in entry.unique_id:
            continue
        state = hass.states.get(entry.entity_id).state
        if entry.unique_id == "goodhome_d1_connectivity":
            assert state == "off"  # stays available to show the disconnection
        else:
            assert state == "unavailable", entry.entity_id


# ---------------------------------------------------------------- mode entities agree


@pytest.fixture
async def slow_confirm(hass: HomeAssistant, mock_api: FakeGoodHomeAPI, config_entry: MockConfigEntry):
    """Commands are never confirmed by the cloud, and checking takes forever."""
    from unittest.mock import patch

    with (
        patch("custom_components.goodhome.entity.POLLING_INTERVAL", 3600),
        patch("custom_components.goodhome.climate.DEBOUNCE_DELAY", 3600),
    ):
        await setup_entry(hass, config_entry)
        yield mock_api
        await hass.config_entries.async_unload(config_entry.entry_id)


@pytest.mark.parametrize(
    ("domain", "service", "unique_id", "data"),
    [
        ("select", "select_option", "goodhome_target_mode_d1", {"option": "manual_eco"}),
        ("switch", "turn_off", "goodhome_d1_noprog", {}),
    ],
    ids=["mode-select", "manual-switch"],
)
async def test_mode_command_elsewhere_clears_the_thermostat(
    hass: HomeAssistant, slow_confirm: FakeGoodHomeAPI, domain, service, unique_id, data
) -> None:
    """The thermostat kept showing its own pending preset for up to 40 s."""
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    await call(hass, "climate", "set_preset_mode", climate, preset_mode="eco")
    assert hass.states.get(climate).attributes["preset_mode"] == "eco"  # pending

    await call(hass, domain, service, entity_id(hass, domain, unique_id), **data)
    assert hass.states.get(climate).attributes["preset_mode"] == "comfort"  # cloud: targetMode 9


async def test_thermostat_mode_clears_the_mode_select(
    hass: HomeAssistant, slow_confirm: FakeGoodHomeAPI
) -> None:
    select = entity_id(hass, "select", "goodhome_target_mode_d1")
    await call(hass, "select", "select_option", select, option="manual_eco")
    assert hass.states.get(select).state == "manual_eco"  # pending

    await call(hass, "climate", "set_hvac_mode", entity_id(hass, "climate", "goodhome_climate_d1"), hvac_mode=HVACMode.OFF)
    assert hass.states.get(select).state == "forced_comfort"  # cloud: targetMode 9


async def test_mode_picked_after_a_temperature_is_not_undone(
    hass: HomeAssistant, slow_confirm: FakeGoodHomeAPI
) -> None:
    """A temperature still in its debounce used to land later and undo the new mode."""
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    await call(hass, "climate", "set_temperature", climate, temperature=21)
    await call(hass, "select", "select_option", entity_id(hass, "select", "goodhome_target_mode_d1"), option="manual_eco")

    state = hass.states.get(climate)
    assert state.attributes["temperature"] == 20.0  # pending 21 dropped
    climate_entity = hass.data["climate"].get_entity(climate)
    assert climate_entity._debounce_task is None
    slow_confirm.set_temperature.assert_not_called()


# ---------------------------------------------------------------- cloud booleans


async def test_string_booleans_from_the_cloud(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    """The cloud may send "0"/"1": bool("0") is True."""
    loaded.devices[0]["state"]["selfLearningImprove"] = "0"
    loaded.devices[1]["connected"] = "0"
    await refresh(hass)

    assert hass.states.get(entity_id(hass, "binary_sensor", "goodhome_d1_self_learning_improve")).state == "off"
    assert hass.states.get(entity_id(hass, "climate", "goodhome_climate_d2")).state == "unavailable"
    assert hass.states.get(entity_id(hass, "binary_sensor", "goodhome_d2_connectivity")).state == "off"


# ---------------------------------------------------------------- end of absence


async def _put_in_absence(hass: HomeAssistant, api: FakeGoodHomeAPI, *modes: int) -> None:
    """Give the radiators these modes (5 long absence, 12 short absence...), then refresh."""
    for device, mode in zip(api.devices, modes, strict=False):
        device["state"]["targetMode"] = mode
        device["state"]["holidayTimeout"] = "2099-01-01T12:00:00.000Z"
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


def _apply_parameters(api: FakeGoodHomeAPI):
    def apply(device_id, parameters):
        next(d for d in api.devices if d["id"] == device_id)["state"].update(parameters)
        return True

    api.set_parameters.side_effect = apply


async def _press(hass: HomeAssistant, entity: str) -> None:
    await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: entity}, blocking=True)


@pytest.mark.parametrize("mode", [5, 12])
async def test_end_absence_action_goes_back_to_the_schedule(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, mode
) -> None:
    await _put_in_absence(hass, loaded, mode)
    _apply_parameters(loaded)
    climate = entity_id(hass, "climate", "goodhome_climate_d1")

    await call(hass, DOMAIN, "end_absence", climate)

    loaded.set_parameters.assert_called_once_with("d1", {"noprog": False, "targetMode": 0})
    assert hass.states.get(climate).state == HVACMode.AUTO
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(climate).attributes["preset_mode"] != "away"  # confirmed


async def test_end_absence_action_leaves_other_modes_alone(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    await _put_in_absence(hass, loaded, 5, 1)  # Salon away, Bureau in manual comfort
    climates = [entity_id(hass, "climate", f"goodhome_climate_{d}") for d in ("d1", "d2")]

    await call(hass, DOMAIN, "end_absence", climates)
    await hass.async_block_till_done(wait_background_tasks=True)

    loaded.set_parameters.assert_called_once()
    assert loaded.set_parameters.call_args.args[0] == "d1"


async def test_end_absence_button_of_one_radiator(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    await _put_in_absence(hass, loaded, 5, 12)
    _apply_parameters(loaded)
    button = entity_id(hass, "button", "goodhome_d2_end_absence")

    await _press(hass, button)
    await hass.async_block_till_done(wait_background_tasks=True)

    loaded.set_parameters.assert_called_once_with("d2", {"noprog": False, "targetMode": 0})
    assert loaded.devices[0]["state"]["targetMode"] == 5  # the other radiator stays away


async def test_end_absence_button_refused_outside_an_absence(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    button = entity_id(hass, "button", "goodhome_d1_end_absence")  # Salon: forced comfort
    with pytest.raises(HomeAssistantError, match="not in an absence"):
        await _press(hass, button)
    loaded.set_parameters.assert_not_called()


async def test_end_all_absences_button(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await _put_in_absence(hass, loaded, 5, 61)  # Bureau follows its schedule
    _apply_parameters(loaded)
    button = entity_id(hass, "button", f"goodhome_{entry.entry_id}_end_all_absences")

    await _press(hass, button)
    await hass.async_block_till_done(wait_background_tasks=True)

    loaded.set_parameters.assert_called_once_with("d1", {"noprog": False, "targetMode": 0})
    assert loaded.devices[1]["state"]["targetMode"] == 61


async def test_end_all_absences_button_with_every_radiator_away(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await _put_in_absence(hass, loaded, 5, 12)
    _apply_parameters(loaded)

    await _press(hass, entity_id(hass, "button", f"goodhome_{entry.entry_id}_end_all_absences"))
    await hass.async_block_till_done(wait_background_tasks=True)

    assert sorted(c.args[0] for c in loaded.set_parameters.call_args_list) == ["d1", "d2"]


async def test_end_all_absences_button_refused_without_absence(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    with pytest.raises(HomeAssistantError, match="No radiator"):
        await _press(hass, entity_id(hass, "button", f"goodhome_{entry.entry_id}_end_all_absences"))
    loaded.set_parameters.assert_not_called()


async def test_account_device_holds_the_global_button(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    from homeassistant.helpers import device_registry as dr

    from custom_components.goodhome import async_remove_config_entry_device
    from custom_components.goodhome.entity import account_identifier

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    registry = er.async_get(hass)
    button = registry.async_get(entity_id(hass, "button", f"goodhome_{entry.entry_id}_end_all_absences"))
    device = dr.async_get(hass).async_get(button.device_id)

    assert account_identifier(entry.entry_id) in device.identifiers
    assert device.entry_type is dr.DeviceEntryType.SERVICE
    assert device.name == "GoodHome"
    assert not await async_remove_config_entry_device(hass, entry, device)  # removed with the integration


# ---------------------------------------------------------------- review fixes (2.1.1)


async def test_power_unknown_without_duty_cycle(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    """No duty cycle reported: unknown, not a false 0 W in the energy data."""
    salon = entity_id(hass, "sensor", "goodhome_d1_power_consumption")
    del loaded.devices[0]["state"]["dutyCycle"]
    await refresh(hass)
    assert hass.states.get(salon).state == "unknown"


@pytest.mark.parametrize("mode", [0, 71, 99])
async def test_climate_no_preset_for_undecoded_modes(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, mode
) -> None:
    """0 is short-lived and 71 not decoded yet: no made-up "manual" preset."""
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    loaded.devices[0]["state"]["targetMode"] = mode
    await refresh(hass)
    assert hass.states.get(climate).attributes["preset_mode"] is None


def _entity(hass: HomeAssistant, domain: str, entity_id: str):
    from homeassistant.helpers.entity_component import DATA_INSTANCES

    return hass.data[DATA_INSTANCES][domain].get_entity(entity_id)


async def test_older_failed_command_keeps_the_newer_state(
    hass: HomeAssistant, slow_confirm: FakeGoodHomeAPI
) -> None:
    """Off then on quickly: if "off" is refused after "on" was sent, the switch still shows on."""
    import asyncio

    switch = entity_id(hass, "switch", "goodhome_d1_window")  # off in the cloud
    release = asyncio.Event()

    async def slow_refusal(device_id, name, value):
        if not value:
            await release.wait()
            raise GoodHomeConnectionError("HTTP 500")
        # accepted; the cloud reports it later

    slow_confirm.set_parameter.side_effect = slow_refusal
    # Straight to the entity: newer Home Assistant queues service calls to the
    # same platform (PARALLEL_UPDATES), but commands also come from elsewhere
    entity = _entity(hass, "switch", switch)
    turn_off = hass.async_create_task(entity.async_turn_off())
    await asyncio.sleep(0)
    await entity.async_turn_on()
    release.set()
    with pytest.raises(HomeAssistantError):
        await turn_off
    assert hass.states.get(switch).state == "on"  # still waiting for the cloud


async def test_older_command_accepted_late_is_not_confirmed(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, caplog
) -> None:
    """A late answer to an older command doesn't replace the newer one's confirmation."""
    import asyncio

    comfort = entity_id(hass, "number", "goodhome_d1_comfTemp")
    release = asyncio.Event()

    async def setpoint(device_id, name, value):
        if value == 21:
            await release.wait()
        loaded.devices[0]["state"][name] = value
        return True

    loaded.set_setpoint.side_effect = setpoint
    entity = _entity(hass, "number", comfort)
    first = hass.async_create_task(entity.async_set_native_value(21))
    await asyncio.sleep(0)
    await entity.async_set_native_value(22)
    release.set()
    await first
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "comfTemp=21.0" not in caplog.text  # never waited for


# ---------------------------------------------------------------- Home Assistant guidelines


async def test_failed_command_says_why_in_the_users_language(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    switch = entity_id(hass, "switch", "goodhome_d1_window")
    loaded.set_parameter.side_effect = GoodHomeConnectionError("GoodHome refused the change (HTTP 500)")
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "switch", "turn_on", switch)
    assert err.value.translation_key == "command_failed"
    assert str(err.value) == (
        f"GoodHome did not accept the command for {switch} (window=True): "
        "GoodHome refused the change (HTTP 500)"
    )


async def test_wrong_request_is_a_validation_error(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    """A wrong request is the user's to fix, not a GoodHome failure."""
    from homeassistant.exceptions import ServiceValidationError

    select = entity_id(hass, "select", "goodhome_target_mode_d1")
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "select", "select_option", select, option="auto_frost")
    assert "cannot be selected" in str(err.value)


async def test_identify_button(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    button = entity_id(hass, "button", "goodhome_d2_identify")
    state = hass.states.get(button)
    assert state.attributes["device_class"] == "identify"
    assert state.name == "Bureau Identify"

    await _press(hass, button)
    loaded.identify_device.assert_called_once_with("d2")

    loaded.identify_device.side_effect = GoodHomeConnectionError("down")
    with pytest.raises(HomeAssistantError, match="down"):
        await _press(hass, button)


async def test_thermostat_named_after_its_radiator(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d1")
    assert hass.states.get(climate).name == "Salon"


async def test_sensor_units_and_classes(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    duty = hass.states.get(entity_id(hass, "sensor", "goodhome_d1_duty_cycle"))
    assert "device_class" not in duty.attributes  # a duty cycle isn't a power factor
    assert duty.attributes["unit_of_measurement"] == "%"
    days = hass.states.get(entity_id(hass, "sensor", "goodhome_d1_self_learning_days"))
    assert days.attributes["device_class"] == "duration"
    assert days.attributes["unit_of_measurement"] == "d"
    power = hass.states.get(entity_id(hass, "sensor", "goodhome_d1_power_consumption"))
    assert power.attributes["unit_of_measurement"] == "W"


async def test_no_english_only_descriptions(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    for unique_id in ("goodhome_d1_window", "goodhome_d1_noprog"):
        assert "description" not in hass.states.get(entity_id(hass, "switch", unique_id)).attributes
    assert "description" not in hass.states.get(entity_id(hass, "number", "goodhome_d1_comfTemp")).attributes


def test_icons_match_translation_keys() -> None:
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    strings = json.loads((COMPONENT / "strings.json").read_text(encoding="utf-8"))
    for platform, keys in icons["entity"].items():
        for key in keys:
            assert key in strings["entity"][platform], f"{platform}.{key}"
    assert set(icons["services"]) == set(strings["services"])
    for module in COMPONENT.glob("*.py"):
        assert "_attr_icon" not in module.read_text(encoding="utf-8"), module.name


@pytest.mark.parametrize("path", ["strings.json", "translations/en.json", "translations/fr.json"])
def test_every_error_is_translated(path) -> None:
    import re

    used = {
        key
        for module in COMPONENT.glob("*.py")
        for key in re.findall(r'translated_error\(\s*"(\w+)"', module.read_text(encoding="utf-8"))
    }
    assert len(used) >= 8
    messages = json.loads((COMPONENT / path).read_text(encoding="utf-8"))["exceptions"]
    assert used == set(messages)


# ---------------------------------------------------------------- review fixes


@pytest.fixture
def slow_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    """The cloud takes its time to report a command: the change stays pending."""
    monkeypatch.setattr("custom_components.goodhome.entity.POLLING_INTERVAL", 600)


async def _unload(hass: HomeAssistant) -> None:
    """Unloading cancels the confirmations still waiting."""
    await hass.config_entries.async_unload(hass.config_entries.async_entries(DOMAIN)[0].entry_id)
    await hass.async_block_till_done()


async def test_end_absence_right_after_starting_one(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, slow_confirmation
) -> None:
    """Someone comes back before the cloud reports the absence: it still ends."""
    climate = entity_id(hass, "climate", "goodhome_climate_d2")
    await call(hass, DOMAIN, "set_short_absence", climate, duration={"hours": 8})
    assert hass.states.get(climate).attributes["preset_mode"] == "away"  # not reported yet

    await call(hass, DOMAIN, "end_absence", climate)

    assert loaded.set_parameters.call_args.args == ("d2", {"noprog": False, "targetMode": 0})
    await _unload(hass)


@pytest.mark.parametrize("button", ["goodhome_d2_end_absence", "end_all_absences"])
async def test_end_absence_buttons_right_after_starting_one(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, slow_confirmation, config_entry: MockConfigEntry, button
) -> None:
    climate = entity_id(hass, "climate", "goodhome_climate_d2")
    await call(hass, DOMAIN, "set_short_absence", climate, duration={"hours": 8})
    if button == "end_all_absences":
        button = f"goodhome_{config_entry.entry_id}_end_all_absences"

    await _press(hass, entity_id(hass, "button", button))

    assert loaded.set_parameters.call_args.args == ("d2", {"noprog": False, "targetMode": 0})
    await _unload(hass)


async def test_default_mode_is_confirmed_by_the_schedule(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, caplog: pytest.LogCaptureFixture
) -> None:
    """Mode 0 hands back to the schedule: the radiator reports its schedule's mode."""

    def back_to_schedule(device_id, parameters):
        loaded.devices[0]["state"]["targetMode"] = 61
        return True

    loaded.set_parameters.side_effect = back_to_schedule
    select = entity_id(hass, "select", "goodhome_target_mode_d1")
    await call(hass, "select", "select_option", select, option="default")
    await hass.async_block_till_done(wait_background_tasks=True)

    assert "not confirmed" not in caplog.text
    assert hass.states.get(select).state == "auto_eco"


async def test_house_thermostat_follows_radiators_after_a_rename(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, config_entry: MockConfigEntry
) -> None:
    house = entity_id(hass, "climate", f"goodhome_{config_entry.entry_id}_house")
    er.async_get(hass).async_update_entity(house, new_entity_id="climate.maison")
    await hass.async_block_till_done()

    await call(hass, "climate", "set_temperature", entity_id(hass, "climate", "goodhome_climate_d1"), temperature=25)
    await asyncio.sleep(0)  # state change listeners run on the next loop turn

    assert hass.states.get("climate.maison").attributes["temperature"] == 21.5  # (25 + 18) / 2, at once
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_rename_drops_a_change_not_reported_yet(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, slow_confirmation
) -> None:
    select = entity_id(hass, "select", "goodhome_target_mode_d1")
    await call(hass, "select", "select_option", select, option="forced_eco")
    assert hass.states.get(select).state == "forced_eco"  # shown, not reported yet

    er.async_get(hass).async_update_entity(select, new_entity_id="select.salon_mode")
    await hass.async_block_till_done()

    assert hass.states.get("select.salon_mode").state == "forced_comfort"  # what the radiator reports
    await _unload(hass)
