"""Tests for the account device's controls, which act on every radiator."""
from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.const import ATTR_ENTITY_ID, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.goodhome.entity import account_identifier
from custom_components.goodhome.goodhome_api import GoodHomeConnectionError

from .conftest import DOMAIN, FakeGoodHomeAPI, setup_entry

CENTRAL_KEYS = {
    "button": ["end_all_absences", "start_long_absence", "start_short_absence"],
    "select": ["house_mode"],
    "number": ["short_absence_duration"],
    "datetime": ["long_absence_end"],
    "climate": ["house"],
}


@pytest.fixture
async def loaded(hass: HomeAssistant, mock_api: FakeGoodHomeAPI, config_entry: MockConfigEntry, no_delays):
    await setup_entry(hass, config_entry)
    return mock_api


def central(hass: HomeAssistant, platform: str, key: str) -> str:
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    found = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"goodhome_{entry.entry_id}_{key}")
    assert found, key
    return found


async def set_modes(hass: HomeAssistant, api: FakeGoodHomeAPI, *modes: int) -> None:
    """Give the radiators these targetModes, then refresh."""
    for device, mode in zip(api.devices, modes, strict=True):
        device["state"]["targetMode"] = mode
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


def radiators_apply(api: FakeGoodHomeAPI, reported: int | None = None) -> None:
    """The cloud applies what is sent; reported: the targetMode the radiators then report."""

    def apply(device_id, parameters):
        state = next(d for d in api.devices if d["id"] == device_id)["state"]
        state.update(parameters)
        if reported is not None:
            state["targetMode"] = reported
        return True

    api.set_parameters.side_effect = apply


def sent(api: FakeGoodHomeAPI) -> dict[str, dict]:
    return {call.args[0]: call.args[1] for call in api.set_parameters.call_args_list}


async def select_house_mode(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call(
        "select", "select_option", {ATTR_ENTITY_ID: central(hass, "select", "house_mode"), "option": option},
        blocking=True,
    )


async def press(hass: HomeAssistant, key: str) -> None:
    await hass.services.async_call(
        "button", "press", {ATTR_ENTITY_ID: central(hass, "button", key)}, blocking=True
    )


async def test_account_device_holds_every_central_control(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    entities = er.async_get(hass)
    account = dr.async_get(hass).async_get(
        entities.async_get(central(hass, "button", "end_all_absences")).device_id
    )
    assert account is not None
    assert account_identifier(entry.entry_id) in account.identifiers
    on_account = {
        entity.unique_id for entity in er.async_entries_for_device(entities, account.id)
    }
    assert on_account == {
        f"goodhome_{entry.entry_id}_{key}" for keys in CENTRAL_KEYS.values() for key in keys
    }


# ---------------------------------------------------------------- house mode


@pytest.mark.parametrize(
    ("modes", "shown"),
    [
        ((60, 61), "auto"),  # both on their schedule, in different periods
        ((4, 30), "auto"),
        ((1, 1), "comfort"),
        ((2, 2), "eco"),
        ((3, 3), "frost"),
        ((61, 2), STATE_UNKNOWN),  # they differ
        ((5, 5), STATE_UNKNOWN),  # in an absence
        ((9, 9), STATE_UNKNOWN),  # forced comfort: back to the schedule later
    ],
)
async def test_house_mode_shows_the_mode_radiators_share(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, modes, shown
) -> None:
    await set_modes(hass, loaded, *modes)
    assert hass.states.get(central(hass, "select", "house_mode")).state == shown


async def test_house_mode_ignores_offline_radiators(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    loaded.devices[1]["connected"] = False
    await set_modes(hass, loaded, 2, 61)
    assert hass.states.get(central(hass, "select", "house_mode")).state == "eco"

    radiators_apply(loaded)
    await select_house_mode(hass, "frost")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert set(sent(loaded)) == {"d1"}


async def test_house_mode_auto_puts_every_radiator_back_on_its_schedule(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    await set_modes(hass, loaded, 5, 2)  # one away, one in manual eco
    radiators_apply(loaded, reported=61)
    select = central(hass, "select", "house_mode")

    await select_house_mode(hass, "auto")
    assert hass.states.get(select).state == "auto"  # shown at once

    assert sent(loaded) == {
        "d1": {"noprog": False, "targetMode": 0},
        "d2": {"noprog": False, "targetMode": 0},
    }
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(select).state == "auto"  # reported by the radiators


@pytest.mark.parametrize(("option", "mode"), [("comfort", 1), ("eco", 2), ("frost", 3)])
async def test_house_mode_manual_modes(hass: HomeAssistant, loaded: FakeGoodHomeAPI, option, mode) -> None:
    await set_modes(hass, loaded, 61, 60)
    radiators_apply(loaded)

    await select_house_mode(hass, option)
    await hass.async_block_till_done(wait_background_tasks=True)

    # Manual (noprog), so radiators following their schedule leave it
    assert sent(loaded) == {
        "d1": {"noprog": True, "targetMode": mode},
        "d2": {"noprog": True, "targetMode": mode},
    }
    assert hass.states.get(central(hass, "select", "house_mode")).state == option
    target_mode = er.async_get(hass).async_get_entity_id("select", DOMAIN, "goodhome_target_mode_d2")
    assert hass.states.get(target_mode).state == f"manual_{option}"


async def test_house_mode_not_reported_shows_what_radiators_report(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI
) -> None:
    await set_modes(hass, loaded, 61, 60)
    select = central(hass, "select", "house_mode")

    await select_house_mode(hass, "eco")  # the cloud accepts it, the radiators never change
    assert hass.states.get(select).state == "eco"
    await hass.async_block_till_done(wait_background_tasks=True)

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=4))
    await hass.async_block_till_done()
    assert hass.states.get(select).state == "auto"


async def test_house_mode_refused_by_the_cloud(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    await set_modes(hass, loaded, 61, 60)
    loaded.set_parameters.side_effect = GoodHomeConnectionError("no answer")
    select = central(hass, "select", "house_mode")

    with pytest.raises(HomeAssistantError, match="no answer"):
        await select_house_mode(hass, "frost")
    assert hass.states.get(select).state == "auto"


def test_selector_manual_modes_are_sent_as_manual() -> None:
    from custom_components.goodhome.central import (
        HOUSE_MODE_OPTIONS,
        HOUSE_MODE_TARGET_MODES,
    )
    from custom_components.goodhome.select import MANUAL_OPTIONS, TARGET_MODES

    assert set(HOUSE_MODE_OPTIONS.values()) == MANUAL_OPTIONS
    for house_mode, option in HOUSE_MODE_OPTIONS.items():
        assert TARGET_MODES[option] == HOUSE_MODE_TARGET_MODES[house_mode]


# ---------------------------------------------------------------- long absence


async def set_absence_end(hass: HomeAssistant, end: datetime) -> None:
    await hass.services.async_call(
        "datetime", "set_value",
        {ATTR_ENTITY_ID: central(hass, "datetime", "long_absence_end"), "datetime": end},
        blocking=True,
    )


async def test_long_absence_for_every_radiator(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    radiators_apply(loaded)
    end = (dt_util.now() + timedelta(days=8)).replace(hour=0, minute=0, second=0, microsecond=0)
    await set_absence_end(hass, end)
    assert dt_util.parse_datetime(hass.states.get(central(hass, "datetime", "long_absence_end")).state) == end

    await press(hass, "start_long_absence")
    await hass.async_block_till_done(wait_background_tasks=True)

    parameters = sent(loaded)
    assert set(parameters) == {"d1", "d2"}
    for sent_parameters in parameters.values():
        assert sent_parameters["targetMode"] == 5
        # Sent as UTC; the cloud reports it back as local time labelled UTC
        sent_end = datetime.strptime(sent_parameters["holidayTimeout"], "%Y-%m-%dT%H:%M:%S.000Z")
        assert sent_end.replace(tzinfo=dt_util.UTC) == dt_util.as_utc(end)
    climate = er.async_get(hass).async_get_entity_id("climate", DOMAIN, "goodhome_climate_d2")
    assert hass.states.get(climate).attributes["preset_mode"] == "away"


async def test_long_absence_needs_an_end(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    assert hass.states.get(central(hass, "datetime", "long_absence_end")).state == STATE_UNKNOWN
    with pytest.raises(HomeAssistantError, match="Set the end of the long absence first"):
        await press(hass, "start_long_absence")
    loaded.set_parameters.assert_not_called()


@pytest.mark.parametrize(("days", "error"), [(-1, "is past"), (400, "within a year")])
async def test_long_absence_end_must_be_soon_and_ahead(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, days, error
) -> None:
    await set_absence_end(hass, dt_util.now() + timedelta(days=days))
    with pytest.raises(HomeAssistantError, match=error):
        await press(hass, "start_long_absence")
    loaded.set_parameters.assert_not_called()


# ---------------------------------------------------------------- short absence


async def test_short_absence_for_every_radiator(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    duration = central(hass, "number", "short_absence_duration")
    assert float(hass.states.get(duration).state) == 8  # like the thermostat's Away preset
    assert hass.states.get(duration).attributes["unit_of_measurement"] == "h"
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: duration, "value": 3}, blocking=True
    )
    before = dt_util.utcnow()

    await press(hass, "start_short_absence")
    await hass.async_block_till_done(wait_background_tasks=True)

    parameters = sent(loaded)
    assert set(parameters) == {"d1", "d2"}
    for sent_parameters in parameters.values():
        assert sent_parameters["targetMode"] == 12
        end = datetime.strptime(sent_parameters["overrideTime"], "%Y-%m-%dT%H:%M:%S.000Z")
        assert timedelta(hours=3) - timedelta(seconds=1) <= end.replace(tzinfo=dt_util.UTC) - before
        assert end.replace(tzinfo=dt_util.UTC) - before <= timedelta(hours=3, minutes=1)


@pytest.mark.parametrize("hours", [0, 73])
async def test_short_absence_duration_limits_match_the_app(
    hass: HomeAssistant, loaded: FakeGoodHomeAPI, hours
) -> None:
    with pytest.raises(Exception, match="range"):
        await hass.services.async_call(
            "number", "set_value",
            {ATTR_ENTITY_ID: central(hass, "number", "short_absence_duration"), "value": hours},
            blocking=True,
        )


# ---------------------------------------------------------------- after a restart


async def test_inputs_are_kept_across_restarts(
    hass: HomeAssistant, mock_api: FakeGoodHomeAPI, config_entry: MockConfigEntry, no_delays
) -> None:
    end = (dt_util.now() + timedelta(days=5)).replace(microsecond=0)
    prefix = "goodhome"  # entity ids the account device's entities get
    # One cache for both: each mock_restore_cache call replaces the previous one
    mock_restore_cache_with_extra_data(
        hass,
        [
            (State(f"datetime.{prefix}_long_absence_end", end.isoformat()), {}),
            (
                State(f"number.{prefix}_short_absence_duration", "5"),
                {"native_value": 5.0, "native_unit_of_measurement": "h", "native_min_value": 1.0,
                 "native_max_value": 72.0, "native_step": 1.0},
            ),
        ],
    )

    await setup_entry(hass, config_entry)

    assert central(hass, "datetime", "long_absence_end") == f"datetime.{prefix}_long_absence_end"
    central_settings = config_entry.runtime_data.central
    assert central_settings.long_absence_end == dt_util.as_utc(end)
    assert central_settings.short_absence == timedelta(hours=5)
    assert float(hass.states.get(f"number.{prefix}_short_absence_duration").state) == 5



@pytest.mark.parametrize("option", ["auto", "eco"])
async def test_house_mode_with_every_radiator_offline(hass: HomeAssistant, loaded: FakeGoodHomeAPI, option) -> None:
    for device in loaded.devices:
        device["connected"] = False
    await set_modes(hass, loaded, 61, 61)

    with pytest.raises(HomeAssistantError):
        await select_house_mode(hass, option)
    loaded.set_parameters.assert_not_called()
    assert hass.states.get(central(hass, "select", "house_mode")).state == STATE_UNKNOWN


# ---------------------------------------------------------------- house thermostat


async def house_call(hass: HomeAssistant, service: str, domain: str = "climate", **data) -> None:
    await hass.services.async_call(
        domain, service, {ATTR_ENTITY_ID: central(hass, "climate", "house"), **data}, blocking=True
    )


async def test_house_thermostat_shows_the_radiators_together(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    state = hass.states.get(central(hass, "climate", "house"))
    assert state.attributes["current_temperature"] == 18.8  # (19.5 + 18) / 2
    assert state.attributes["temperature"] == 19.0  # average target, on half degrees
    assert state.state == STATE_UNKNOWN  # Salon forced comfort (manual), Bureau on its schedule
    assert state.attributes["hvac_action"] == "heating"
    assert state.attributes["hvac_modes"] == ["auto", "heat", "off"]

    await set_modes(hass, loaded, 60, 61)
    assert hass.states.get(central(hass, "climate", "house")).state == "auto"


async def test_house_thermostat_idle_or_off(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    for device in loaded.devices:
        device["state"]["dutyCycle"] = 0
    await set_modes(hass, loaded, 3, 61)
    assert hass.states.get(central(hass, "climate", "house")).attributes["hvac_action"] == "idle"
    await set_modes(hass, loaded, 3, 3)
    state = hass.states.get(central(hass, "climate", "house"))
    assert (state.state, state.attributes["hvac_action"]) == ("off", "off")


async def test_house_thermostat_sets_every_radiator(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    def apply(device_id, temperature):
        state = next(d for d in loaded.devices if d["id"] == device_id)["state"]
        state.update(targetTemp=temperature, overrideTemp=temperature, targetMode=8, noprog=True)
        return True

    loaded.set_temperature.side_effect = apply
    house = central(hass, "climate", "house")

    await house_call(hass, "set_temperature", temperature=21.5)
    assert hass.states.get(house).attributes["temperature"] == 21.5  # shown at once
    await hass.async_block_till_done(wait_background_tasks=True)

    assert sorted(call.args for call in loaded.set_temperature.call_args_list) == [("d1", 21.5), ("d2", 21.5)]
    state = hass.states.get(house)
    assert (state.state, state.attributes["temperature"]) == ("heat", 21.5)  # reported by the radiators


@pytest.mark.parametrize(
    ("service", "data", "parameters"),
    [
        ("set_hvac_mode", {"hvac_mode": "auto"}, {"noprog": False, "targetMode": 0}),
        ("set_hvac_mode", {"hvac_mode": "heat"}, {"noprog": True, "targetMode": 1}),
        ("set_hvac_mode", {"hvac_mode": "off"}, {"noprog": True, "targetMode": 3}),
        ("turn_on", {}, {"noprog": False, "targetMode": 0}),
        ("turn_off", {}, {"noprog": True, "targetMode": 3}),
    ],
)
async def test_house_thermostat_modes(hass: HomeAssistant, loaded: FakeGoodHomeAPI, service, data, parameters) -> None:
    radiators_apply(loaded)
    await house_call(hass, service, **data)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert sent(loaded) == {"d1": parameters, "d2": parameters}


async def test_house_thermostat_absences(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    radiators_apply(loaded)
    await house_call(hass, "set_short_absence", domain=DOMAIN, duration={"hours": 2})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert {parameters["targetMode"] for parameters in sent(loaded).values()} == {12}
    assert set(sent(loaded)) == {"d1", "d2"}

    loaded.set_parameters.reset_mock()
    end = dt_util.now() + timedelta(days=3)
    await house_call(hass, "set_long_absence", domain=DOMAIN, until=end.isoformat())
    await hass.async_block_till_done(wait_background_tasks=True)
    assert {parameters["targetMode"] for parameters in sent(loaded).values()} == {5}

    loaded.set_parameters.reset_mock()
    await house_call(hass, "end_absence", domain=DOMAIN)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert sent(loaded) == {
        "d1": {"noprog": False, "targetMode": 0},
        "d2": {"noprog": False, "targetMode": 0},
    }


async def test_house_thermostat_leaves_offline_radiators_out(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    loaded.devices[0]["connected"] = False
    await set_modes(hass, loaded, 9, 61)
    state = hass.states.get(central(hass, "climate", "house"))
    assert (state.state, state.attributes["current_temperature"]) == ("auto", 18.0)

    await house_call(hass, "set_temperature", temperature=19)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [call.args for call in loaded.set_temperature.call_args_list] == [("d2", 19)]

    loaded.devices[1]["connected"] = False
    await set_modes(hass, loaded, 9, 61)
    assert hass.states.get(central(hass, "climate", "house")).state == "unavailable"


async def test_house_thermostat_without_radiators(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    """Called while every radiator is offline (e.g. between two polls)."""
    from custom_components.goodhome.climate import GoodHomeHouseClimate

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    house = GoodHomeHouseClimate(entry, "house", {})
    assert house.native_current_temperature is None
    assert house.native_target_temperature is None
    assert house.hvac_action is None
    with pytest.raises(HomeAssistantError):
        await house.async_set_temperature(temperature=20)


async def test_house_thermostat_reports_the_first_error(hass: HomeAssistant, loaded: FakeGoodHomeAPI) -> None:
    calls = []

    def fail_once(device_id, parameters):
        calls.append(device_id)
        if len(calls) == 1:
            raise GoodHomeConnectionError("no answer")
        return True

    loaded.set_parameters.side_effect = fail_once
    with pytest.raises(HomeAssistantError, match="no answer"):
        await house_call(hass, "set_hvac_mode", hvac_mode="off")
    assert sorted(calls) == ["d1", "d2"]  # the other radiator still got it
