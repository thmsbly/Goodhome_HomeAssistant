"""Shared helpers for GoodHome entities."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime
import logging
import re
from typing import TYPE_CHECKING, Any, TypedDict

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    ABSENCE_MODES,
    DOMAIN,
    LONG_ABSENCE_MODE,
    POLLING_INTERVAL,
    POLLING_MAX_ATTEMPTS,
    SHORT_ABSENCE_MODE,
)
from .goodhome_api import GoodHomeError
from .models import GoodHomeCoordinator

_LOGGER = logging.getLogger(__name__)


def translated_error(
    key: str, *, invalid_request: bool = False, **placeholders: object
) -> HomeAssistantError:
    """An error shown in the user's language (exceptions in strings.json).

    invalid_request: the request itself is wrong (ServiceValidationError),
    rather than GoodHome failing to carry it out.
    """
    error = ServiceValidationError if invalid_request else HomeAssistantError
    return error(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders={name: str(value) for name, value in placeholders.items()} or None,
    )


def cloud_time(moment: datetime) -> str:
    """A time to send to the cloud: UTC, e.g. 2026-12-05T18:30:00.000Z."""
    return dt_util.as_utc(moment).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def read_cloud_time(value) -> datetime | None:
    """A time the cloud reports (overrideTime, holidayTimeout), in UTC.

    The cloud labels local time as UTC: a short absence sent until 19:20Z
    comes back as 20:20Z for a radiator in Paris. Read it as local time,
    in Home Assistant's time zone.
    """
    if not isinstance(value, str) or not value:
        return None
    parsed = dt_util.parse_datetime(value.rstrip("Zz"))
    if parsed is None:
        return None
    return dt_util.as_utc(parsed.replace(tzinfo=None))


def read_cloud_end(value) -> datetime | None:
    """An end time the cloud reports, or None when it was never set.

    The cloud sends 1970-01-01 for an end time never set.
    """
    moment = read_cloud_time(value)
    return moment if moment is not None and moment.year >= 2000 else None


def cloud_time_attribute(value) -> str | None:
    """A cloud end time as an attribute: local ISO time with its offset."""
    moment = read_cloud_end(value)
    return dt_util.as_local(moment).isoformat() if moment is not None else None


# Where each absence keeps its end time
ABSENCE_END_PARAMETERS: dict[Any, str] = {SHORT_ABSENCE_MODE: "overrideTime", LONG_ABSENCE_MODE: "holidayTimeout"}


def absence_end(state: dict) -> datetime | None:
    """End of the radiator's current absence (short: overrideTime, long: holidayTimeout)."""
    end_parameter = ABSENCE_END_PARAMETERS.get(state.get("targetMode"))
    return read_cloud_end(state.get(end_parameter)) if end_parameter else None


def in_absence(device: dict | None) -> bool:
    """The radiator is in a short or long absence."""
    state = (device or {}).get("state") or {}
    return state.get("targetMode") in ABSENCE_MODES


def climate_unique_id(device_id: str) -> str:
    """Unique id of a radiator's thermostat (the actions target it)."""
    return f"goodhome_climate_{device_id}"


def account_identifier(entry_id: str) -> tuple[str, str]:
    """Device registry identifier of the account device (buttons for all radiators)."""
    return (DOMAIN, f"account_{entry_id}")


def account_device_info(entry_id: str) -> DeviceInfo:
    """The account device: holds the entities that act on every radiator."""
    return DeviceInfo(
        identifiers={account_identifier(entry_id)},
        name="GoodHome",
        manufacturer="GoodHome",
        entry_type=dr.DeviceEntryType.SERVICE,
    )


def model_power_watts(state: dict) -> int | None:
    """Rated power read from the model name (e.g. "DLRIRFH1800" -> 1800 W)."""
    match = re.search(r"(\d+)$", state.get("codeName") or "")
    return int(match.group(1)) if match else None


def rated_power_watts(state: dict, override: int | None) -> int | None:
    """Rated power set by the user in the options, else the model's."""
    return override or model_power_watts(state)


def as_bool(value) -> bool | None:
    """Cloud booleans come as true/false, 0/1 or "0"/"1"; None if unknown."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    return str(value).lower() in ("1", "true")


def _version(value) -> str | None:
    return str(value) if value not in (None, "") else None


@callback
def async_get_radiator_device(
    hass: HomeAssistant, entry_id: str, device_id: str
) -> dr.DeviceEntry | None:
    """The radiator's device in the registry, owned by this config entry."""
    registry = dr.async_get(hass)
    identifier = (DOMAIN, device_id)
    # HA 2026.10 deprecates async_get_device (identifiers are only unique
    # within a config entry; it stops working in 2027.8). Older versions
    # don't have its replacement.
    if hasattr(registry, "async_get_device_by_identifier"):
        return registry.async_get_device_by_identifier(identifier, entry_id)
    return registry.async_get_device(identifiers={identifier})


class DeviceVersions(TypedDict):
    """Versions shown on the device page (DeviceInfo keys)."""

    model: str | None
    sw_version: str | None
    hw_version: str | None


def device_versions(state: dict | None) -> DeviceVersions:
    """Model, firmware and hardware versions from the cloud, for the device page."""
    state = state or {}
    return DeviceVersions(
        model=state.get("codeName") or None,
        sw_version=_version(state.get("fwVer")),
        hw_version=_version(state.get("HwVer")),
    )


def goodhome_device_info(device_id: str, name: str, state: dict | None) -> DeviceInfo:
    """Device page entry of a radiator."""
    return DeviceInfo(
        identifiers={(DOMAIN, device_id)},
        name=name,
        manufacturer="GoodHome",
        **device_versions(state),
    )


class GoodHomeEntity(CoordinatorEntity[GoodHomeCoordinator]):
    """Base of every GoodHome entity: one radiator, read from the coordinator."""

    def __init__(self, coordinator: GoodHomeCoordinator, device: dict) -> None:
        super().__init__(coordinator)
        self._device_id: str = device["id"]
        self._device_name: str = device["name"]

    def _get_device(self) -> dict | None:
        """This radiator in the last poll, or None if it is gone."""
        return next(
            (d for d in self.coordinator.data or [] if d["id"] == self._device_id), None
        )

    @property
    def available(self) -> bool:
        """Unavailable when the cloud can't be polled or the radiator is offline."""
        if not super().available:
            return False
        device = self._get_device()
        if not device:
            return False
        # as_bool: the cloud may send "0", which bool() would read as online
        return as_bool(device.get("connected")) is True

    @property
    def device_info(self) -> DeviceInfo:
        device = self._get_device() or {}
        return goodhome_device_info(
            self._device_id, device.get("name") or self._device_name, device.get("state")
        )


# For type checkers only: the mixin goes before GoodHomeEntity in the bases
if TYPE_CHECKING:
    _ConfirmBase = GoodHomeEntity
else:
    _ConfirmBase = object


class GoodHomeConfirmMixin(_ConfirmBase):
    """Confirm a command in the background, so service calls return at once.

    The cloud takes a while to reflect a change. Entities show an optimistic
    state, then poll the coordinator here until the change shows up (or the
    timeout passes) and finally call ``on_done`` to drop the optimistic state.
    A newer command cancels the pending confirmation. Must come before
    GoodHomeEntity in the bases.
    """

    _confirm_task: asyncio.Task | None = None
    # Counts the commands: an answer that arrives after a newer command was
    # sent must not clear or confirm what the newer one shows.
    _command_serial = 0
    # The thermostat, the mode selector and the manual mode switch all drive
    # the radiator's mode. When one sends a command, the others drop what
    # they still show or are about to send: the newest command wins.
    _controls_mode = False

    def _mode_signal(self) -> str:
        return f"{DOMAIN}_mode_command_{self._device_id}"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._controls_mode:
            self.async_on_remove(
                async_dispatcher_connect(self.hass, self._mode_signal(), self._async_mode_changed_elsewhere)
            )

    @callback
    def _async_announce_mode_command(self) -> None:
        """Tell the radiator's other mode entities that this one sent a command."""
        async_dispatcher_send(self.hass, self._mode_signal(), self)

    @callback
    def _async_mode_changed_elsewhere(self, sender) -> None:
        if sender is self:
            return
        self._async_start_command()
        self._async_drop_pending()
        self.async_write_ha_state()

    @callback
    def _async_start_command(self) -> int:
        """A new command replaces the previous one: returns its serial."""
        self._async_cancel_confirmation()
        self._command_serial += 1
        return self._command_serial

    async def _async_send_and_confirm(
        self,
        serial: int,
        send: Callable[[], Awaitable[None]],
        check: Callable[[], bool],
        description: str,
        on_done: Callable[[], None],
    ) -> None:
        """Send a command, then confirm it in the background.

        Raises HomeAssistantError, with the cause, if the command fails. If a
        newer command was sent meanwhile, the optimistic state is the newer
        one's: kept.
        """
        try:
            await send()
        except GoodHomeError as err:
            if serial == self._command_serial:
                on_done()
                self.async_write_ha_state()
            raise translated_error(
                "command_failed", entity=self.entity_id, command=description, error=err
            ) from err
        if serial == self._command_serial:
            self._async_confirm_in_background(check, f"{self.entity_id} {description}", on_done)

    def _async_drop_pending(self) -> None:
        """Forget the optimistic state (and pending commands) of this entity."""

    def _async_cancel_confirmation(self) -> None:
        if self._confirm_task is not None and not self._confirm_task.done():
            self._confirm_task.cancel()
        self._confirm_task = None

    def _async_confirm_in_background(
        self,
        check: Callable[[], bool],
        description: str,
        on_done: Callable[[], None],
    ) -> None:
        self._async_cancel_confirmation()
        self._confirm_task = self.hass.async_create_background_task(
            self._async_confirm(check, description, on_done),
            name=f"goodhome confirm {self.entity_id}",
        )

    async def _async_confirm(
        self,
        check: Callable[[], bool],
        description: str,
        on_done: Callable[[], None],
    ) -> None:
        for attempt in range(1, POLLING_MAX_ATTEMPTS + 1):
            await asyncio.sleep(POLLING_INTERVAL)
            await self.coordinator.async_request_refresh()
            if check():
                _LOGGER.debug("%s confirmed after %s polls", description, attempt)
                break
        else:
            _LOGGER.warning(
                "%s not confirmed after %ss: showing the state the radiator reports",
                description,
                POLLING_MAX_ATTEMPTS * POLLING_INTERVAL,
            )
        on_done()
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        # Nothing will confirm or clear a change shown before the cloud reports
        # it: drop it, or an entity added again (entity id rename) keeps it
        self._async_start_command()
        self._async_drop_pending()
        await super().async_will_remove_from_hass()



@callback
def async_add_devices(
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    build: Callable[[GoodHomeCoordinator, Any, dict], Iterable[Entity]],
) -> None:
    """Add entities for every radiator now, and for radiators that show up later.

    build(coordinator, api, device) returns a radiator's entities. A radiator
    added in the GoodHome app appears at the next poll, without reloading
    the integration.
    """
    coordinator, api = entry.runtime_data.coordinator, entry.runtime_data.api
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        new = [d for d in coordinator.data or [] if d["id"] not in known]
        if not new:
            return
        known.update(d["id"] for d in new)
        async_add_entities([entity for device in new for entity in build(coordinator, api, device)])

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))
