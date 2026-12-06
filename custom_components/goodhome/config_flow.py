"""Config flow for the GoodHome integration."""
from collections.abc import Mapping
import logging
from typing import Any

from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
import voluptuous as vol

from .const import (
    CONF_POWER_OVERRIDES,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_POWER,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .entity import model_power_watts
from .goodhome_api import GoodHomeAPI, GoodHomeAuthError, GoodHomeConnectionError
from .models import async_get_goodhome_session

_LOGGER = logging.getLogger(__name__)

CONF_DEVICE = "device"
CONF_POWER = "power"


class GoodHomeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for GoodHome."""

    VERSION = 1

    async def _async_validate_login(self, email: str, password: str) -> str | None:
        """Try to log in. Return an error key for the form, or None on success."""
        session = async_get_goodhome_session(self.hass)
        try:
            await GoodHomeAPI(session, email, password).login()
        except GoodHomeAuthError:
            return "invalid_auth"
        except GoodHomeConnectionError:
            return "cannot_connect"
        except Exception:  # pylint: disable=broad-except
            _LOGGER.exception("Unexpected error during GoodHome login")
            return "unknown"
        return None

    async def _async_abort_if_account_configured(self, email: str) -> None:
        """Abort if this account already has an entry.

        Emails are case-insensitive: Me@x.com and me@x.com are the same
        account. Older entries keep their original unique_id, hence the loop.
        """
        await self.async_set_unique_id(email.lower())
        self._abort_if_unique_id_configured()
        for entry in self._async_current_entries(include_ignore=False):
            if str(entry.data.get(CONF_EMAIL, "")).strip().lower() == email.lower():
                raise AbortFlow("already_configured")

    async def async_step_user(self, user_input=None):
        """Handle the initial step."""
        errors = {}

        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]
            await self._async_abort_if_account_configured(email)

            # Test the login
            if error := await self._async_validate_login(email, password):
                errors["base"] = error
            else:
                return self.async_create_entry(
                    title=f"GoodHome ({email})",
                    data={
                        CONF_EMAIL: email,
                        CONF_PASSWORD: password,
                    },
                )

        # Show the form
        data_schema = vol.Schema({
            vol.Required(CONF_EMAIL): str,
            vol.Required(CONF_PASSWORD): str,
        })

        return self.async_show_form(
            step_id="user",
            data_schema=data_schema,
            errors=errors,
        )

    async def async_step_import(self, import_data: dict):
        """Import the account from configuration.yaml (YAML setup is retired)."""
        email = import_data[CONF_EMAIL].strip()
        await self._async_abort_if_account_configured(email)

        if error := await self._async_validate_login(email, import_data[CONF_PASSWORD]):
            return self.async_abort(reason=error)
        return self.async_create_entry(
            title=f"GoodHome ({email})",
            data={CONF_EMAIL: email, CONF_PASSWORD: import_data[CONF_PASSWORD]},
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]):
        """Start re-login when GoodHome rejects the stored credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Ask for the new password and update the existing entry."""
        errors = {}
        entry = self._get_reauth_entry()
        email = entry.data.get(CONF_EMAIL, "")

        if user_input is not None:
            password = user_input[CONF_PASSWORD]
            if error := await self._async_validate_login(email, password):
                errors["base"] = error
            else:
                # Same entry: entities and their settings are kept
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: password}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={"email": email},
            errors=errors,
        )

    async def async_step_reconfigure(self, user_input=None):
        """Change the password of the account (the integration's ⋮ menu → Reconfigure)."""
        errors = {}
        entry = self._get_reconfigure_entry()
        current_email = str(entry.data.get(CONF_EMAIL, ""))

        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]
            # Another account would be another entry: its radiators differ
            if email.lower() != current_email.strip().lower():
                return self.async_abort(reason="wrong_account")
            if error := await self._async_validate_login(email, password):
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_EMAIL: email, CONF_PASSWORD: password}
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema({
                vol.Required(CONF_EMAIL, default=current_email): str,
                vol.Required(CONF_PASSWORD): str,
            }),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Get the options flow for this handler."""
        return GoodHomeOptionsFlow(config_entry)


class GoodHomeOptionsFlow(config_entries.OptionsFlow):
    """Options: poll interval and rated power per radiator."""

    def __init__(self, config_entry):
        """Initialize options flow."""
        # Not self.config_entry: HA only provides it since 2024.12 (the minimum is
        # 2024.11) and refuses assignment since 2025.12. Another name works on all.
        self._entry = config_entry

    def _save(self, **changes):
        # async_create_entry replaces all options: merge them
        return self.async_create_entry(title="", data={**self._entry.options, **changes})

    async def async_step_init(self, user_input=None):
        """Let the user pick what to configure."""
        return self.async_show_menu(step_id="init", menu_options=["settings", "device_power"])

    async def async_step_settings(self, user_input=None):
        """Poll interval."""
        if user_input is not None:
            return self._save(**user_input)

        current = self._entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        return self.async_show_form(
            step_id="settings",
            data_schema=vol.Schema({
                vol.Required(CONF_SCAN_INTERVAL, default=current): vol.All(
                    NumberSelector(NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=1,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )),
                    vol.Coerce(int),
                ),
            }),
        )

    async def async_step_device_power(self, user_input=None):
        """Rated power of one radiator, for the power consumption sensor."""
        loaded = self._entry.state is config_entries.ConfigEntryState.LOADED
        devices = (self._entry.runtime_data.coordinator.data or []) if loaded else []
        if not devices:
            return self.async_abort(reason="no_devices")

        overrides = dict(self._entry.options.get(CONF_POWER_OVERRIDES, {}))

        if user_input is not None:
            device_id = user_input[CONF_DEVICE]
            power = int(user_input[CONF_POWER])
            if power:
                overrides[device_id] = power
            else:
                overrides.pop(device_id, None)  # 0 = back to the model's value
            return self._save(**{CONF_POWER_OVERRIDES: overrides})

        def label(device):
            if device["id"] in overrides:
                return f"{device['name']} — {overrides[device['id']]} W (manual)"
            model = model_power_watts(device.get("state") or {})
            return f"{device['name']} — {model} W (model)" if model else f"{device['name']} — unknown"

        return self.async_show_form(
            step_id="device_power",
            data_schema=vol.Schema({
                vol.Required(CONF_DEVICE): SelectSelector(SelectSelectorConfig(
                    options=[SelectOptionDict(value=d["id"], label=label(d)) for d in devices],
                    mode=SelectSelectorMode.DROPDOWN,
                )),
                vol.Required(CONF_POWER, default=0): vol.All(
                    NumberSelector(NumberSelectorConfig(
                        min=0, max=MAX_POWER, step=1, unit_of_measurement="W",
                        mode=NumberSelectorMode.BOX,
                    )),
                    vol.Coerce(int),
                ),
            }),
        )
