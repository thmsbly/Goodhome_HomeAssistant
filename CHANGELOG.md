# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [2.5.1] - 2026-12-25

### Fixed
- Ending an absence right after starting one (before the cloud reports it, up to 2 minutes) was ignored: `goodhome.end_absence`, a radiator's **End absence** button and **End all absences** now end it. With the blueprints, someone coming home just after everyone left no longer leaves the radiators in eco for hours
- Picking `default` in the mode selector is confirmed when the radiator goes back to its schedule, instead of a "not confirmed" warning 3 minutes later
- After an entity id rename, the house thermostat follows the radiators again at once, and an entity no longer keeps showing a change the cloud had not reported yet

## [2.5.0] - 2026-12-25

### Added
- 🌡️ **House thermostat** on the GoodHome device (`climate.goodhome_house`): set the temperature once and every radiator gets it, or switch them all to Auto, Heat or Frost protection. Shows the radiators' average temperature, and follows their changes at once. The GoodHome absence actions work on it too

## [2.4.0] - 2026-12-25

### Added
- 🏠 **Whole-house controls** on the GoodHome device, for every radiator at once:
  - **House mode**: Auto (each radiator back on its schedule), Comfort, Eco or Frost protection (manual). Shows the mode the radiators share
  - **Start long absence** until the **Long absence end** date, and **Start short absence** for the **Short absence duration** (8 hours by default). Both inputs are kept across restarts

### Changed
- The mode selector's manual modes (`manual_comfort`, `manual_eco`, `manual_frost`) are sent as manual, like the thermostat's Heat and Off, so a radiator following its schedule leaves it
- **End all absences** leaves offline radiators out, like the other whole-house controls
- CI type-checks the integration with mypy against Home Assistant's type hints; Dependabot keeps mypy up to date
- Dependabot waits 7 days after a release before proposing it, runs on Monday morning (Paris time), and also updates the ruff hook in `.pre-commit-config.yaml`

## [2.3.0] - 2026-12-06

### Added
- 🔔 **Identify** button on each radiator: makes it blink
- **Reconfigure** (integration ⋮ menu): update the account password at any time, without waiting for Home Assistant to ask
- Field descriptions in the setup, re-login and options forms

### Changed
- Error messages are translated (English, French), and a refused command now says why (e.g. `HTTP 500`, no answer within 30 s) instead of only "did not accept"
- Wrong requests (a mode the radiator sets itself, a radiator not in an absence…) are reported as such, not as GoodHome failures
- The thermostat is named after its radiator's device, like Home Assistant's own thermostats: renaming the device renames it. Entity IDs don't change
- The heating power (duty cycle) sensor is no longer labelled a power factor; the self-learning days sensor is a duration
- The device information sensor is disabled on new installs (the device page shows the same versions); existing installs keep it
- Icons are defined in `icons.json`, the actions have icons too
- Removed the English-only `description` attributes of the switches and setpoints

### Fixed
- Home Assistant 2026.12 warned that reading device info as a dictionary will stop working in 2027.12

## [2.2.0] - 2026-12-06

### Added
- 📐 Three automation blueprints, with import buttons in the README: short absence when nobody is home, end absences when someone comes home, long absence for holidays from a calendar (ends before the event, with a preheat time)

### Fixed
- The power consumption sensor showed 0 W when the radiator didn't report its duty cycle: it is now unknown, as it already was without a rated power
- Several commands sent at once (e.g. **End all absences** on 4 radiators) could fail without the last ones being sent: waiting for the commands before them counted against their 30-second limit
- A command refused by the cloud after a newer one was sent cleared what the newer one showed; a late answer to an older command also replaced the newer one's confirmation
- The thermostat showed the **Manual** preset for mode 0 and for unknown modes (such as 71): it now shows no preset
- `goodhome.set_short_absence`, `goodhome.set_long_absence` and `goodhome.end_absence` only existed once the account was connected, so automations using them could fail validation at startup. They are now registered with the integration, like `goodhome.identify_device`
- The YAML import's login errors had no text

### Security
- Connection errors in the log and the diagnostics no longer include request URLs, which carry the GoodHome account id and the session id

### Changed
- Thermostats, mode selectors, switches, setpoints and buttons each handle one command at a time (Home Assistant's `PARALLEL_UPDATES`)
- Removed unused code: the token-only setup (it couldn't renew its token), the single-radiator read, unused translations

## [2.1.0] - 2026-12-06

### Added
- ⏹️ **End absence** button on each radiator: back to its schedule (refused when the radiator isn't in an absence)
- ⏹️ **End all absences** button, on a new GoodHome account device: ends the absence of every radiator in one, the others keep their mode
- `goodhome.end_absence` action: ends the absence of the chosen radiators, skipping those not in an absence (e.g. in an automation when someone comes home)

## [2.0.1] - 2026-12-06

### Changed
- 🔗 The integration's **Documentation** and **Report issue** links in Home Assistant now open this repository instead of the original one

### Fixed
- 🐛 The device page update used `async_get_device`, deprecated in Home Assistant 2026.10 and removed in 2027.8. Radiators are now looked up with `async_get_device_by_identifier` when Home Assistant has it

### Technical
- CI also runs the tests on the newest test kit (recent Home Assistant, Python 3.14) and lints with ruff; Dependabot keeps the GitHub Actions, the newest test kit and ruff up to date
- `.pre-commit-config.yaml` runs the same ruff check before each commit

## [2.0.0] - 2026-12-04

### ⚠️ Breaking changes
- The options of `select.xxx_target_mode` are now stable identifiers (`forced_comfort`, `auto_eco`…) instead of French labels. The UI shows them translated (English or French), but automations that use `Forcé Confort` & co must be updated (see the table in the README)
- The YAML configuration (`goodhome:` in configuration.yaml) is no longer used: an email / password account is imported into the UI automatically, and a repair notification asks you to remove the section. A token configuration (`user_id` / `token`) must be set up again from the UI
- Home Assistant 2024.11 minimum (instead of 2024.1)

### Added
- ⚙️ Options: update interval (30 s to 1 h) and rated power per radiator for the consumption sensor
- 🌐 Select modes are translated into the Home Assistant language
- 🩺 Diagnostics download, without email, password or tokens
- 🏷️ Each radiator's device page shows its model and firmware and hardware versions (updated when the firmware changes)
- 🗓️ **Auto** mode on the thermostat: the radiator goes back to its schedule (as in ESPHome_GoodHome, Heat and Off turn manual mode on)
- 🔥 The thermostat shows **Heating** / **Idle** from the duty cycle
- 🗂️ Tidier device page: switches and setpoints under "Configuration", connectivity, fault and learning sensors under "Diagnostic"; the setpoint sensors (duplicates of the `number` entities) are disabled by default on new installs
- 💾 Lighter database: extra attributes are no longer recorded in the history (still available in templates)
- 🌐 The thermostat's "Manual" preset is translated
- ➕ A radiator added in the GoodHome app shows up without reloading the integration; a radiator removed from the account can be deleted from its device page
- 🕒 **Absence end** sensor (timestamp): when the current short or long absence ends
- ⏱️ `goodhome.set_short_absence` action: short absence for a chosen time (1 hour to 3 days, as in the GoodHome app), e.g. 8 hours on every radiator at once
- 🏖️ `goodhome.set_long_absence` action: long absence (holidays) until a date
- 🔐 Re-login after a GoodHome password change: Home Assistant asks for the new password instead of requiring you to delete and re-add the integration (entities and settings kept)

### Security
- 🔒 Requests to GoodHome no longer follow HTTP redirects: the token and credentials can no longer be forwarded to another server
- 🔒 The `goodhome.identify_device` service only sends the id of a known radiator to the cloud (before, an arbitrary value ended up in the request URL)
- 🔒 Diagnostics hide the account id in the last error message, and the account hash (`userHash`) and device code (`codeId`) from the radiator data
- 🔒 The access token can no longer appear in the logs or in diagnostics: some network errors copied the request headers into their message

### Fixed
- 🐛 Setting the thermostat (climate) temperature crashed: `set_temperature` was defined twice in the API client
- 🐛 Token expiry: a refusal at the Socket.io handshake was never handled, and the integration stayed stuck until a restart
- 🐛 An API error returned an empty list: at startup, no entity was created; HA now retries (`ConfigEntryNotReady`)
- 🐛 Credentials rejected at startup: a clear error instead of a half-loaded integration
- 🐛 Commands (switch, select, number, climate) blocked the service call for up to 40 s; confirmation now happens in the background
- 🐛 A failed command raises an error shown in the UI instead of only being logged
- 🐛 When the GoodHome cloud is unreachable, entities become unavailable instead of showing stale values
- 🐛 The options flow no longer opened since HA 2025.12
- 🐛 The `goodhome.identify_device` service only existed with the YAML configuration; it is now available with UI configuration and reports errors
- 🐛 The "self-learning improving" sensor had no proper name (it was named like the radiator); binary sensor names are translated
- 🐛 Power consumption is "unknown" instead of 0 W when the radiator's power is not known (set it in the options)
- 🐛 Picking `auto_comfort` during an eco period of the schedule (or `auto_eco` during a comfort period) was never confirmed. The radiator goes back to its schedule but reports the current period (61 instead of 60). Any schedule mode now confirms them, so the selector shows what the radiator reports instead of waiting 3 minutes and logging a warning
- 🐛 The same account could be added twice with a different email case (`Me@x.com` / `me@x.com`)
- 🐛 The mode selector stayed available when its radiator was offline
- 🐛 Mode 0 ("default") is no longer shown as Off: the thermostat shows Auto or Heat depending on manual mode
- 🐛 The "Problem" sensor no longer turns on when the cloud sends an empty fault code
- 🐛 The optimistic value of an unconfirmed `number` stayed on screen forever
- 🐛 Climate attributes crashed when `targetTemp` was empty
- 🐛 Mode 30 (auto eco after absence) is shown as the `eco` preset instead of `manual`
- 🐛 Select platform with the YAML configuration (KeyError)
- 🐛 `climate.set_temperature` with an `hvac_mode` ignored the mode; it is now applied (with Off, only frost protection is sent)
- 🐛 `climate.turn_on` / `climate.turn_off` were refused: Off switches to frost protection, On hands back to the schedule (Auto)
- 🐛 An off-step setpoint (19.25 °C) was sent rounded to 19.2 °C and never confirmed; it is now snapped to the half degree
- 🐛 A login answer without a token asked for a new password; it is now treated as a temporary cloud failure
- 🐛 An unreadable answer (invalid encoding) was not handled
- 🐛 After a command, the next refresh reads the full radiator list again instead of relying on the cache
- 🐛 Setting a temperature and then picking a mode within 3 s: the delayed temperature landed afterwards and undid the new mode. The thermostat, the mode selector and the manual mode switch now cancel each other's pending commands and display (the newest command wins), instead of showing a stale value for up to 40 s
- 🐛 A slow GoodHome cloud could hold a command or a refresh for minutes (several chained requests, each waiting in line); each call now gives up after 30 s
- 🐛 The thermostat's **Away** preset and the selector's **Short absence** / **Long absence** sent the mode without an end time: the radiator kept its old one, long past on live radiators, and the absence could end at once. Away and Short absence now last 8 hours; Long absence asks for `goodhome.set_long_absence` unless the radiator already has a future end date
- 🐛 The `override_time` attribute showed the cloud's raw text, a local time labelled UTC: read as a date, it was 1 h off (2 h in summer). It is now a local time with its offset, empty when never set (1970); the long absence end shows in a new `holiday_timeout` attribute
- 🐛 A radiator reported as `"0"` (string) by the cloud was shown online, and "self-learning improving" as on
- 🐛 Mode 4 (energy-saving period of the schedule at the frost protection temperature) was unknown: the mode selector showed "unknown" and the thermostat "Manual". It is now `auto_frost` (read-only), and the thermostat shows Auto with the Eco preset
- 🐛 Commands looked like they failed: the GoodHome cloud often takes 1.5-2 min to report a change, and the integration showed the old state again after 40 s, until the change showed up a minute later. Confirmation now waits up to 3 min (every 15 s instead of every 5 s: HA does not refresh more often than every 10 s on request)
- 🔧 "Auto eco (absence)" (30) and "Auto frost protection" (4), set by the radiator itself, are shown in the mode selector but refused with a clear error (use `default` or the thermostat's **Auto** to go back to the schedule)
- 🔧 `hacs.json`: removed the obsolete `domains` key, added the minimum HA version

### Technical
- Asynchronous API client (aiohttp, one shared cookie-less session, like the original client) instead of `requests` in a thread: no more blocked thread per call
- The coordinator receives its config entry explicitly, as HA 2026.8 requires
- The thermostat provides the `native_*` temperature members of HA 2026.11 (the old names stop working in 2027.11) and keeps the old ones for older versions: no more deprecation warnings in the log
- Runtime data in `entry.runtime_data` instead of `hass.data`
- One base class for all entities and a single setup path

## [1.0.0] - 2025-11-11

### Added
- 🎉 First version of the GoodHome integration
- ✅ Full Climate platform support (thermostat)
- ✅ Sensors (temperature, humidity, duty cycle, etc.)
- ✅ Binary sensors (connectivity, problems, self-learning)
- ✅ Switches (window, presence, self-learning, manual mode)
- ✅ Select for targetMode modes (12 modes)
- 🔐 Email/password login with automatic token refresh
- 🚀 HTTP 304 Not Modified cache optimisation
- 🔄 Optimistic state with confirmation polling (40 seconds max)
- 🌐 Headers matching the official GoodHome app
- 🇫🇷 French and English translations
- ⚙️ UI configuration (config flow)
- 📱 Entities grouped by device
- 🎯 Compatible with the ESPHome_GoodHome modes

### Optimisations
- ETag cache to reduce bandwidth (50-70% gain)
- Smart polling with centralised constants (8 × 5 s = 40 s)
- Automatic cache invalidation after a change

### Technical
- Socket.io API for the initial connection
- REST API v1 for commands and states
- Matching `access-token` and `if-none-match` headers
- Boolean parameters as JSON (`true/false`)
- targetMode modes 0-70 supported
