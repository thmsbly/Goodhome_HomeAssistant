"""GoodHome date and time: the end of the global long absence."""
from __future__ import annotations

from datetime import datetime

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .central import GoodHomeAccountEntity


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the platform (config entry)."""
    async_add_entities([GoodHomeLongAbsenceEnd(entry, "long_absence_end")])


class GoodHomeLongAbsenceEnd(GoodHomeAccountEntity, DateTimeEntity, RestoreEntity):
    """When the long absence that "Start long absence" sends ends.

    Kept in Home Assistant only (restored after a restart): the radiators get
    it when the button is pressed. Checked then, so it can be set in advance.
    """

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and (end := dt_util.parse_datetime(last.state)) is not None:
            self._central.long_absence_end = dt_util.as_utc(end)

    @property
    def native_value(self) -> datetime | None:
        return self._central.long_absence_end

    async def async_set_value(self, value: datetime) -> None:
        self._central.long_absence_end = dt_util.as_utc(value)
        self.async_write_ha_state()
