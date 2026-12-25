"""GoodHome integration for Home Assistant."""
from datetime import timedelta
import logging

from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    issue_registry as ir,
)
from homeassistant.helpers.typing import UNDEFINED
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
import voluptuous as vol

from .const import CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN
from .entity import account_identifier, async_get_radiator_device, device_versions
from .goodhome_api import GoodHomeAPI, GoodHomeAuthError, GoodHomeError
from .models import (
    GoodHomeConfigEntry,
    GoodHomeCoordinator,
    GoodHomeData,
    async_get_goodhome_session,
)
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

# Legacy YAML configuration: imported into a UI config entry at startup
CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Optional("email"): cv.string,
                vol.Optional("password"): cv.string,
                vol.Optional("user_id"): cv.string,
                vol.Optional("token"): cv.string,
            },
            extra=vol.ALLOW_EXTRA,
        )
    },
    extra=vol.ALLOW_EXTRA,
)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.DATETIME,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


def _create_coordinator(
    hass: HomeAssistant,
    entry: GoodHomeConfigEntry,
    api: GoodHomeAPI,
    scan_interval: int = DEFAULT_SCAN_INTERVAL,
) -> GoodHomeCoordinator:
    """Create the coordinator polling the GoodHome cloud."""

    async def async_update_data() -> list[dict]:
        """Fetch data from API."""
        try:
            return await api.get_devices()
        except GoodHomeAuthError as err:
            # Password changed: HA asks for the new one (reauth flow)
            raise ConfigEntryAuthFailed(f"GoodHome rejected the credentials: {err}") from err
        except GoodHomeError as err:
            raise UpdateFailed(f"Error communicating with GoodHome: {err}") from err

    return DataUpdateCoordinator(
        hass,
        _LOGGER,
        # Required since HA 2026.8 (before: inferred from context, with a warning)
        config_entry=entry,
        name=DOMAIN,
        update_method=async_update_data,
        update_interval=timedelta(seconds=scan_interval),
    )


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the actions and import a YAML configuration, if any."""
    async_setup_services(hass)

    if DOMAIN in config:
        # In the background: the import logs in to the cloud, no reason to delay startup
        hass.async_create_background_task(
            _async_import_yaml(hass, config[DOMAIN]), "goodhome yaml import"
        )
    return True


async def _async_import_yaml(hass: HomeAssistant, conf: dict) -> None:
    """Move a YAML configuration into a config entry, then ask to remove the YAML."""
    email, password = conf.get(CONF_EMAIL), conf.get(CONF_PASSWORD)
    if not (email and password):
        # Token only: cannot be imported, and it expires without a password
        _create_yaml_issue(hass, "deprecated_yaml_token")
        return

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_IMPORT},
        data={CONF_EMAIL: email, CONF_PASSWORD: password},
    )
    if result["type"] is FlowResultType.CREATE_ENTRY or result.get("reason") == "already_configured":
        _create_yaml_issue(hass, "deprecated_yaml")
    else:
        _create_yaml_issue(hass, "deprecated_yaml_import_failed", reason=result.get("reason", "unknown"))


def _create_yaml_issue(hass: HomeAssistant, issue_id: str, **placeholders: str) -> None:
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=issue_id,
        translation_placeholders=placeholders or None,
    )


async def async_setup_entry(hass: HomeAssistant, entry: GoodHomeConfigEntry) -> bool:
    """Set up GoodHome from a config entry."""
    api = GoodHomeAPI(
        async_get_goodhome_session(hass),
        entry.data.get(CONF_EMAIL, ""),
        entry.data.get(CONF_PASSWORD, ""),
    )
    try:
        await api.login()
    except GoodHomeAuthError as err:
        # HA starts the reauth flow: the user enters the new password
        raise ConfigEntryAuthFailed(f"GoodHome rejected the credentials: {err}") from err
    except GoodHomeError as err:
        raise ConfigEntryNotReady(f"Cannot reach GoodHome: {err}") from err

    coordinator = _create_coordinator(
        hass, entry, api, entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    )

    # Raises ConfigEntryNotReady (HA retries) if the cloud does not answer
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = GoodHomeData(coordinator, api, dict(entry.options))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    entry.async_on_unload(
        coordinator.async_add_listener(lambda: _async_sync_device_versions(hass, entry, coordinator))
    )

    return True


@callback
def _async_sync_device_versions(
    hass: HomeAssistant, entry: GoodHomeConfigEntry, coordinator: GoodHomeCoordinator
) -> None:
    """Keep model and firmware on the device page current (HA reads them only once)."""
    registry = dr.async_get(hass)
    for device in coordinator.data or []:
        registered = async_get_radiator_device(hass, entry.entry_id, device["id"])
        if registered is None:
            continue  # created when its entities are added
        # From the cloud data, not a DeviceInfo: since HA 2026.12 those are
        # dataclasses, and reading them as dicts stops working in 2027.12
        versions = device_versions(device.get("state"))
        changed = {
            key
            for key, value in versions.items()
            if value is not None and getattr(registered, key) != value
        }
        if changed:
            # Only what changed: a version the cloud left out stays as it was
            registry.async_update_device(
                registered.id,
                model=versions["model"] if "model" in changed else UNDEFINED,
                sw_version=versions["sw_version"] if "sw_version" in changed else UNDEFINED,
                hw_version=versions["hw_version"] if "hw_version" in changed else UNDEFINED,
            )


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: GoodHomeConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow deleting a radiator from HA once it is gone from the GoodHome account."""
    if account_identifier(entry.entry_id) in device_entry.identifiers:
        return False  # The account device: removed with the integration
    current = (
        {device["id"] for device in entry.runtime_data.coordinator.data or []}
        if entry.state is ConfigEntryState.LOADED
        else set()
    )
    return not any(
        domain == DOMAIN and device_id in current for domain, device_id in device_entry.identifiers
    )


async def _async_options_updated(hass: HomeAssistant, entry: GoodHomeConfigEntry) -> None:
    """Reload when the options change (poll interval, radiator power)."""
    # The listener also fires when the entry data changes (reauth),
    # which already reloads the entry on its own.
    if dict(entry.options) != entry.runtime_data.options:
        await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: GoodHomeConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
