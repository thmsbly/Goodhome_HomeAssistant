"""Tests for the automation blueprints in blueprints/automation/goodhome."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import shutil

from homeassistant.components.blueprint import models, schemas
from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util, yaml as yaml_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockModule,
    MockPlatform,
    async_fire_time_changed,
    async_mock_service,
    mock_integration,
    mock_platform,
)

BLUEPRINTS = Path(__file__).parent.parent / "blueprints"
FOLDER = BLUEPRINTS / "automation" / "goodhome"
RADIATORS = {"entity_id": ["climate.salon", "climate.bureau"]}


@pytest.fixture
def blueprint_dir(hass: HomeAssistant, tmp_path: Path) -> None:
    """Serve this repository's blueprints from Home Assistant's config folder."""
    hass.config.config_dir = str(tmp_path)
    shutil.copytree(BLUEPRINTS, tmp_path / "blueprints")


async def _automation(hass: HomeAssistant, blueprint: str, inputs: dict) -> None:
    assert await async_setup_component(
        hass,
        "automation",
        {"automation": [{"use_blueprint": {"path": f"goodhome/{blueprint}", "input": inputs}}]},
    )
    await hass.async_block_till_done()


def _load(name: str) -> dict:
    return yaml_util.load_yaml(str(FOLDER / name))


@pytest.mark.parametrize("name", sorted(p.name for p in FOLDER.glob("*.yaml")))
def test_blueprint_is_valid(name: str) -> None:
    blueprint = models.Blueprint(_load(name), expected_domain="automation", schema=schemas.BLUEPRINT_SCHEMA)
    assert blueprint.metadata["source_url"].endswith(f"/blueprints/automation/goodhome/{name}")
    assert "radiators" in blueprint.inputs


async def test_absence_when_nobody_home(hass: HomeAssistant, blueprint_dir) -> None:
    calls = async_mock_service(hass, "goodhome", "set_short_absence")
    hass.states.async_set("zone.home", "2")
    await _automation(hass, "absence_when_nobody_home.yaml", {"radiators": RADIATORS})

    hass.states.async_set("zone.home", "0")
    await hass.async_block_till_done()
    assert not calls  # waits 15 minutes by default

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=16))
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == RADIATORS["entity_id"]
    assert calls[0].data["duration"] == {"hours": 8}


async def test_absence_not_started_when_someone_comes_back_first(
    hass: HomeAssistant, blueprint_dir
) -> None:
    calls = async_mock_service(hass, "goodhome", "set_short_absence")
    hass.states.async_set("zone.home", "1")
    await _automation(
        hass,
        "absence_when_nobody_home.yaml",
        {"radiators": RADIATORS, "delay": {"minutes": 30}, "duration": {"hours": 12}},
    )

    hass.states.async_set("zone.home", "0")
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=20))
    await hass.async_block_till_done()
    hass.states.async_set("zone.home", "1")
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=40))
    await hass.async_block_till_done()
    assert not calls


@pytest.mark.parametrize(("arrival", "ends"), [("1", True), ("3", True), ("unavailable", False)])
async def test_end_absences_on_arrival(hass: HomeAssistant, blueprint_dir, arrival, ends) -> None:
    calls = async_mock_service(hass, "goodhome", "end_absence")
    hass.states.async_set("zone.home", "0")
    await _automation(hass, "end_absences_on_arrival.yaml", {"radiators": RADIATORS})

    hass.states.async_set("zone.home", arrival)
    await hass.async_block_till_done()
    assert len(calls) == (1 if ends else 0)
    if ends:
        assert calls[0].data["entity_id"] == RADIATORS["entity_id"]


async def test_end_absences_ignores_changes_while_someone_is_home(
    hass: HomeAssistant, blueprint_dir
) -> None:
    calls = async_mock_service(hass, "goodhome", "end_absence")
    hass.states.async_set("zone.home", "1")
    await _automation(hass, "end_absences_on_arrival.yaml", {"radiators": RADIATORS})

    hass.states.async_set("zone.home", "2")
    await hass.async_block_till_done()
    assert not calls


def _calendar_templates() -> tuple[str, str]:
    data = _load("holidays_from_calendar.yaml")
    return data["conditions"][0]["value_template"], data["actions"][0]["data"]["until"]


@pytest.mark.parametrize(
    ("summary", "matches"),
    [("Holidays", True), ("Summer holidays in Spain", True), ("Dentist", False), (None, False)],
)
async def test_holidays_keyword(hass: HomeAssistant, summary, matches) -> None:
    condition, _ = _calendar_templates()
    variables = {"keyword": "Holidays", "trigger": {"calendar_event": {"summary": summary}}}
    assert Template(condition, hass).async_render(variables) is matches


@pytest.mark.parametrize(
    ("end", "preheat", "expected"),
    [
        # All-day event until the 27th (exclusive): ends at midnight, minus 3 h
        ("2026-12-27", 3, "2026-12-26T21:00:00"),
        # Timed event, with its offset kept
        ("2026-12-27T18:00:00+01:00", 2.5, "2026-12-27T15:30:00+01:00"),
        ("2026-12-27T18:00:00+01:00", 0, "2026-12-27T18:00:00+01:00"),
    ],
)
async def test_holidays_absence_end(hass: HomeAssistant, end, preheat, expected) -> None:
    _, until = _calendar_templates()
    variables = {"preheat": preheat, "trigger": {"calendar_event": {"end": end}}}
    assert Template(until, hass).async_render(variables) == expected


class _Calendar(CalendarEntity):
    """A calendar with fixed events."""

    _attr_name = "Family"

    def __init__(self, events: list[CalendarEvent]) -> None:
        self._events = events

    @property
    def event(self) -> CalendarEvent | None:
        return self._events[0] if self._events else None

    async def async_get_events(self, hass, start_date, end_date) -> list[CalendarEvent]:
        return [e for e in self._events if e.end > start_date and e.start < end_date]


@pytest.mark.parametrize(("summary", "starts"), [("Holidays in Spain", True), ("Dentist", False)])
async def test_holidays_from_calendar(hass: HomeAssistant, blueprint_dir, summary, starts) -> None:
    calls = async_mock_service(hass, "goodhome", "set_long_absence")
    start = dt_util.now().replace(microsecond=0) + timedelta(minutes=5)
    end = start + timedelta(days=7)
    calendar = _Calendar([CalendarEvent(start=start, end=end, summary=summary)])

    async def setup_platform(hass, config, async_add_entities, discovery_info=None):
        async_add_entities([calendar])

    mock_integration(hass, MockModule("test"))
    mock_platform(hass, "test.calendar", MockPlatform(async_setup_platform=setup_platform))
    assert await async_setup_component(hass, "calendar", {"calendar": {"platform": "test"}})
    await hass.async_block_till_done()

    await _automation(
        hass,
        "holidays_from_calendar.yaml",
        {"calendar": "calendar.family", "radiators": RADIATORS, "keyword": "holidays"},
    )
    async_fire_time_changed(hass, start + timedelta(seconds=1))
    await hass.async_block_till_done()

    assert len(calls) == (1 if starts else 0)
    if starts:
        assert calls[0].data["entity_id"] == RADIATORS["entity_id"]
        assert dt_util.parse_datetime(calls[0].data["until"]) == end - timedelta(hours=3)

    # Stop the calendar trigger and the calendar, so no timer outlives the test
    await hass.services.async_call("automation", "turn_off", {"entity_id": "all"}, blocking=True)
    await calendar.async_remove()
