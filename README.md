# GoodHome for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![Release](https://img.shields.io/github/v/release/thmsbly/Goodhome_HomeAssistant)](https://github.com/thmsbly/Goodhome_HomeAssistant/releases)
![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2024.11+-brightgreen.svg)

A Home Assistant integration for **GoodHome** connected radiators. GoodHome is a Kingfisher brand sold by Castorama and Brico Dépôt. The integration talks to the GoodHome cloud, the same one the GoodHome mobile app uses.

## Contents

- [Features](#-features)
- [Installation](#-installation)
- [Configuration](#️-configuration)
- [Entities](#-entities)
- [Actions (services)](#-actions-services)
- [Modes (targetMode)](#-modes-targetmode)
- [How the radiator behaves](#-how-the-radiator-behaves)
- [Blueprints](#-blueprints)
- [Automation examples](#-automation-examples)
- [Energy tracking](#-energy-tracking)
- [Troubleshooting](#-troubleshooting)
- [How it works](#️-how-it-works)
- [Contributing](#-contributing)

## ✨ Features

- 🌡️ **Thermostat** for each radiator: target temperature, Auto / Heat / Off, the Comfort / Eco / Manual / Away presets, and Heating / Idle from the duty cycle
- 🎛️ **Mode selector** with every known radiator mode (forced comfort, auto eco, short absence…), translated into your Home Assistant language
- 🏖️ **Absences**: short absence for a set time, or long absence (holidays) until a date. Both can target several radiators at once, a sensor shows when the absence ends, and buttons end it for one radiator or for all of them
- 🏠 **Whole-house controls** on a GoodHome device: a house thermostat that sets every radiator's temperature at once, one mode for every radiator (Auto, Comfort, Eco, Frost protection), and long or short absences for all of them in one press
- 🔔 **Identify** button on each radiator, to find which one is which
- 📊 **Sensors**: temperature, humidity, heating power (%), estimated power draw (W), comfort, eco and frost protection temperatures, self-learning progress
- 🔧 **Settings**: open window detection, presence sensor, self-learning, manual mode, and the comfort, eco and frost protection temperatures
- 🩺 **Diagnostics**: connectivity, fault, firmware and hardware versions, and a diagnostics download with secrets removed
- ⚙️ **UI setup**: email and password, options for the polling interval and each radiator's power, re-login after a password change, and **Reconfigure** to update the password at any time
- ➕ Radiators added in the GoodHome app show up on their own; radiators removed from the account can be deleted
- 🇬🇧🇫🇷 English and French, error messages included (with the reason GoodHome gave when a command fails)

## 📦 Installation

### Prerequisites

Your radiators must already be set up and connected in the official **GoodHome** app (Android and iOS). You need the email and password of that GoodHome account.

### With HACS (recommended)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=thmsbly&repository=Goodhome_HomeAssistant&category=integration)

Or by hand:

1. In HACS, open the **⋮** menu → **Custom repositories**
2. Add `https://github.com/thmsbly/Goodhome_HomeAssistant` with the **Integration** type
3. Search for **GoodHome** in HACS and download it
4. Restart Home Assistant

To update later, HACS shows a GoodHome update in **Settings** → **Updates**. Install it, then restart Home Assistant.

### Manual installation

1. Copy the `custom_components/goodhome` folder into the `custom_components` folder of your Home Assistant configuration
2. Restart Home Assistant

## ⚙️ Configuration

### Adding the integration

1. Go to **Settings** → **Devices & services**
2. Click **Add integration** and search for **GoodHome**
3. Enter your GoodHome email and password
4. Each radiator shows up as a device with its entities

The same account can only be added once, whatever the case of the email.

### Options

In **Settings** → **Devices & services** → **GoodHome** → **Configure**:

| Option | Default | Range | Description |
|--------|---------|-------|-------------|
| Polling interval | 60 s | 30 s – 1 h | How often Home Assistant reads the GoodHome cloud |
| Radiator power | from the model | 0 – 10,000 W | Rated power of one radiator, used by the power draw sensor. Set 0 to go back to the power read from the model name |

The integration reloads on its own after an option change.

### GoodHome password changed

Home Assistant shows a **Reauthentication required** notification. Click **Reconfigure** in **Settings** → **Devices & services** and enter the new password. The integration reconnects and keeps your entities and settings.

To change the password before Home Assistant notices (for example right after changing it in the GoodHome app), open **Settings** → **Devices & services** → **GoodHome** → **⋮** menu → **Reconfigure**. The email must stay the same: another account is another integration entry.

### Coming from the YAML configuration

`configuration.yaml` is no longer used. A `goodhome:` section with `email` and `password` is imported into the UI at startup, then a notification in **Settings** → **Repairs** asks you to remove the section and restart. A section with `user_id` and `token` can't be imported: add the integration from the UI instead.

## 📱 Entities

Each radiator is a device. Its page shows the model (e.g. `DLRIRFH1800`) and the firmware and hardware versions. Settings are listed under **Configuration**, and connectivity, fault and learning sensors under **Diagnostic**.

Entity IDs come from the radiator name and the entity name. In the examples below, `<radiator>` stands for the radiator name (e.g. `climate.living_room`, `sensor.living_room_humidity`). Entities created by older versions may have IDs based on the radiator id instead (e.g. `climate.4c11aeff52d1`): your IDs are on the device page.

An entity becomes unavailable when its radiator is offline or the GoodHome cloud can't be reached.

### Thermostat (climate)

`climate.<radiator>` shows the room temperature and the target temperature (7–30 °C, 0.5 °C steps). It is named after its radiator: rename the device and the thermostat follows.

**HVAC modes**

| Mode | What is sent | Meaning |
|------|--------------|---------|
| **Auto** | manual mode off, mode 0 | The radiator follows its schedule |
| **Heat** | manual mode on, mode 1 | Manual, at the comfort temperature, with no end time |
| **Off** | manual mode on, mode 3 | Manual frost protection |

`climate.turn_on` goes back to **Auto**, and `climate.turn_off` switches to **Off**.

**Presets**

| Preset | What is sent | Shown when the radiator is in |
|--------|--------------|-------------------------------|
| **Comfort** | forced comfort (9) | 9, 60 |
| **Eco** | forced eco (10) | 4, 10, 30, 61 |
| **Manual** | manual comfort (1) | 1, 2, 3, 8, 70 |
| **Away** | short absence (12) for 8 hours | 5, 12 |

The numbers are the radiator modes described in [Modes](#-modes-targetmode). In any other mode (0, which only lasts until the radiator picks its schedule's mode, or an [unknown mode](#unknown-modes)) the thermostat shows no preset.

**Current action**: **Heating** while the radiator draws power (duty cycle above 0), otherwise **Idle** (or **Off** in frost protection).

> ⚠️ **Changing the temperature sends an override (mode 8).** The radiator holds that temperature in manual mode, and **an override ends a running absence**. To keep an absence, don't move the thermostat: change the eco temperature, or start a new absence afterwards.

**Attributes** (available in templates; only `eco_reason` is kept in the history)

| Attribute | Description |
|-----------|-------------|
| `eco_reason` | Why the radiator is in eco: `manual` (mode 2), `absence` (mode 30, no presence), `schedule` (modes 4 and 61), or empty |
| `comfort_temperature`, `eco_temperature`, `antifreeze_temperature` | The radiator's setpoints |
| `override_temperature` | Temperature of the last override |
| `override_time` | End of the last short absence, as a local time with its offset (e.g. `2026-12-05T20:20:16+01:00`), empty if never set |
| `holiday_timeout` | End of the last long absence, same format |
| `humidity`, `duty_cycle` | Humidity (%) and heating duty cycle (%) |
| `window_open`, `occupancy` | Open window detection and presence sensor settings |
| `window_timeout` | Open window detection delay |
| `self_learning`, `self_learning_improve`, `self_learning_days` | Self-learning on/off, improving, days done (0–14) |
| `firmware_version`, `hardware_version`, `code_name`, `room_name` | Radiator information |
| `fault_system` | Fault code reported by the radiator |
| `temperature_range`, `temperature_color` | `cold` (≤ 12.5 °C, blue), `medium` (≤ 19.5 °C, green) or `hot` (red), for dashboard colours |

### Mode selector (select)

`select.<radiator>_target_mode` shows and sets the radiator mode, with all 14 known modes. See [Modes](#-modes-targetmode) for the list and the option names to use in automations.

Its `target_mode_value` attribute holds the raw mode number reported by the radiator. It is recorded in the history, so an unknown mode shows up there.

### Sensors

| Entity | Unit | Description |
|--------|------|-------------|
| `sensor.<radiator>_current_temperature` | °C | Room temperature |
| `sensor.<radiator>_target_temperature` | °C | Temperature the radiator is aiming for |
| `sensor.<radiator>_humidity` | % | Room humidity |
| `sensor.<radiator>_heating_power` | % | Heating duty cycle: share of time the radiator is heating |
| `sensor.<radiator>_power_consumption` | W | Estimated power draw: duty cycle × rated power (see [Energy tracking](#-energy-tracking)) |
| `sensor.<radiator>_absence_end` | timestamp | When the current short or long absence ends, empty outside an absence |
| `sensor.<radiator>_comfort_temperature` ¹ | °C | Comfort setpoint |
| `sensor.<radiator>_eco_temperature` ¹ | °C | Eco setpoint |
| `sensor.<radiator>_antifreeze_temperature` ¹ | °C | Frost protection setpoint |
| `sensor.<radiator>_auto_learning_days` | d | Self-learning progress, 0 to 14 days (diagnostic) |
| `sensor.<radiator>_device_information` ² | | Firmware and hardware versions (e.g. `FW: 1.2.3 \| HW: 2`), with the model, type, rated power, power source and radiator id as attributes (diagnostic) |

¹ Read-only copies of the number entities, disabled by default on new installs. Enable them in the entity settings if you want them.

² Disabled by default on new installs since 2.3.0: the device page shows the same versions. Enable it for its attributes (rated power, radiator id).

### Binary sensors (diagnostic)

| Entity | Description |
|--------|-------------|
| `binary_sensor.<radiator>_connectivity` | The radiator is connected to the GoodHome cloud |
| `binary_sensor.<radiator>_problem` | The radiator reports a fault (code in the `fault_code` attribute) |
| `binary_sensor.<radiator>_self_learning_improving` | Self-learning is improving the heating |

### Switches (configuration)

| Entity | Description |
|--------|-------------|
| `switch.<radiator>_open_window_detection` | Lower the heating when an open window is detected |
| `switch.<radiator>_presence_sensor` | Use the presence sensor (eco after 20 minutes with nobody in the room, mode 30) |
| `switch.<radiator>_self_learning` | Self-learning of the room's heating time |
| `switch.<radiator>_manual_mode` | Manual mode on (ignores the schedule) or off (follows the schedule) |

### Numbers (configuration)

| Entity | Range | Description |
|--------|-------|-------------|
| `number.<radiator>_comfort_temperature` | 7–30 °C, 0.5 °C steps | Comfort temperature |
| `number.<radiator>_eco_temperature` | 7–30 °C, 0.5 °C steps | Eco temperature |
| `number.<radiator>_antifreeze_temperature` | 7–30 °C, 0.5 °C steps | Frost protection temperature |

A value between two steps (e.g. 19.25 °C) is rounded to the nearest half degree before it is sent.

### Whole-house controls (the GoodHome device)

A **GoodHome** device of its own, listed with the radiators, holds the controls that act on every radiator at once. Radiators that are offline are left out.

| Entity | Description |
|--------|-------------|
| `climate.goodhome_house` | One thermostat for the whole house. Setting its temperature sends every radiator to it at once (an override, as on a radiator's own thermostat: manual, and it ends any absence). Its modes set every radiator: `auto` (back to the schedule), `heat` (manual comfort), `off` (frost protection). Shows the radiators' average temperature, and their target and mode when they share one (otherwise the average target, and unknown mode). The `goodhome.set_short_absence`, `set_long_absence` and `end_absence` actions also work on it |
| `select.goodhome_house_mode` | One mode for every radiator: `auto` (each follows its schedule, any absence ends), `comfort`, `eco` or `frost` (manual modes, kept until changed). Shows the mode the radiators share, or unknown when they differ (an absence, a forced mode…) |
| `datetime.goodhome_long_absence_end` | End of the long absence the button below starts. Set it in advance: it's checked when you press the button |
| `button.goodhome_start_long_absence` | Every radiator in a long absence (frost protection) until that end. Refused with a message when the end is missing, past, or more than a year away |
| `number.goodhome_short_absence_duration` | Length of the short absence the button below starts: 1 to 72 hours, 8 by default |
| `button.goodhome_start_short_absence` | Every radiator in a short absence (eco) for that long |
| `button.goodhome_end_all_absences` | Ends the absence of every radiator in an absence. The others keep their mode |

The end date and the duration are kept by Home Assistant (across restarts), not by the radiators. Each radiator's thermostat shows the change at once; the GoodHome cloud reports it up to 2 minutes later. The house mode shows the new mode right away too, and goes back to what the radiators report if they haven't changed after about 3 minutes.

Entity IDs follow your Home Assistant language: in French, for example, `select.goodhome_mode_de_la_maison`.

### Buttons

| Entity | Device | Description |
|--------|--------|-------------|
| `button.<radiator>_end_absence` | each radiator | Ends this radiator's short or long absence: it goes back to its schedule. Refused with a message when the radiator isn't in an absence |
| `button.<radiator>_identify` | each radiator | Makes the radiator blink, to find which one it is (configuration) |

The buttons that act on every radiator are listed in [Whole-house controls](#whole-house-controls-the-goodhome-device).

## 🧰 Actions (services)

### `goodhome.set_short_absence`

Short absence (eco) for a set time, then the radiator goes back to its previous mode. Same limits as the GoodHome app: 1 hour to 3 days.

| Field | Required | Description |
|-------|----------|-------------|
| target | yes | One or more GoodHome thermostats (`climate` entities) |
| `duration` | yes | How long the absence lasts, 1 hour to 3 days |

```yaml
action: goodhome.set_short_absence
target:
  entity_id:
    - climate.living_room
    - climate.office
data:
  duration:
    hours: 8
```

### `goodhome.set_long_absence`

Long absence (holidays) until a date and time, then the radiator goes back to its previous mode. The end must be in the future and within a year.

| Field | Required | Description |
|-------|----------|-------------|
| target | yes | One or more GoodHome thermostats (`climate` entities) |
| `until` | yes | When the absence ends, in Home Assistant's time zone |

```yaml
action: goodhome.set_long_absence
target:
  entity_id: climate.living_room
data:
  until: "2027-01-02 18:00:00"
```

### `goodhome.end_absence`

Ends the short or long absence of the chosen radiators: they go back to their schedule, as thermostat **Auto** does. A radiator that isn't in an absence keeps its mode, so you can target all of them.

| Field | Required | Description |
|-------|----------|-------------|
| target | yes | One or more GoodHome thermostats (`climate` entities) |

```yaml
action: goodhome.end_absence
target:
  entity_id:
    - climate.living_room
    - climate.office
```

The [End absence buttons](#buttons) do the same from a dashboard.

### `goodhome.identify_device`

Makes a radiator blink so you can find it.

| Field | Required | Description |
|-------|----------|-------------|
| `device_id` | yes | GoodHome id of the radiator (the `device_id` attribute of the device information sensor) |

The radiator's [Identify button](#buttons) does the same without the id.

Only radiators of your account are accepted.

### Standard actions

The usual Home Assistant actions work too: `climate.set_temperature` (with an optional `hvac_mode`), `climate.set_hvac_mode`, `climate.set_preset_mode`, `climate.turn_on`, `climate.turn_off`, `select.select_option`, `switch.turn_on` / `switch.turn_off` and `number.set_value`.

## 🎯 Modes (targetMode)

The radiator always reports a mode number. The mode selector shows it by name, in your Home Assistant language. In automations and scripts, use the **Option** column, which is the same in every language:

```yaml
action: select.select_option
target:
  entity_id: select.living_room_target_mode
data:
  option: forced_comfort
```

| Option | Value | Name in the UI | Description |
|--------|-------|----------------|-------------|
| `default` | 0 | Default (temporary) | Back to the default mode: the radiator returns to its schedule |
| `manual_comfort` | 1 | Manual Comfort | Manual, at the comfort temperature |
| `manual_eco` | 2 | Manual Eco | Manual, at the eco temperature |
| `manual_frost` | 3 | Manual Frost Protection | Manual frost protection (the thermostat shows Off) |
| `auto_frost` | 4 | Auto Frost Protection | Schedule, energy-saving period at the frost protection temperature ² |
| `long_absence` | 5 | Long Absence | Until the long absence end (`holiday_timeout`) ³ |
| `override` | 8 | Manual Override | Manual, at the override temperature. Sent when you change the thermostat's temperature |
| `forced_comfort` | 9 | Forced Comfort | Forced comfort, then back to auto |
| `forced_eco` | 10 | Forced Eco | Forced eco, then back to auto |
| `short_absence` | 12 | Short Absence | Until the short absence end (`override_time`): 8 hours from the selector |
| `eco_auto_absence` | 30 | Eco Auto (no presence) | Eco after 20+ minutes with nobody in the room ² |
| `auto_comfort` | 60 | Auto Comfort | Schedule, comfort period ⁴ |
| `auto_eco` | 61 | Auto Eco | Schedule, eco period ⁴ |
| `manual` | 70 | Manual | Manual (recent firmware) |

² Set by the radiator itself, from its schedule (4) or its presence sensor (30). They show up in the selector but can't be selected: pick `default` or set the thermostat to **Auto** to go back to the schedule.

³ A long absence needs an end date. The selector only accepts `long_absence` when the radiator already has a future end date (set in the GoodHome app or with `goodhome.set_long_absence`). Otherwise use `goodhome.set_long_absence`.

⁴ `auto_comfort` and `auto_eco` both put the radiator back on its schedule, and the radiator then reports the schedule's current period. Picking `auto_comfort` during an eco period shows `auto_eco`, and the other way round.

⚠️ Up to version 1.0.0, the options were French labels (`Forcé Confort`…). Automations that use them must switch to the identifiers above.

### Unknown modes

Some radiators report modes that aren't documented anywhere. For those the selector shows **unknown** and the thermostat shows no preset; the raw number is in the selector's `target_mode_value` attribute.

Mode **71** has been seen on a radiator following its schedule. It lasted about 2 minutes before a switch to comfort or to eco after no presence, with the comfort target and the radiator heating hard. It looks like preheating before a comfort period, but this isn't confirmed. If you see it or another unknown mode, please open an issue with what the radiator was doing.

## 🧠 How the radiator behaves

- **Commands take time.** The GoodHome cloud reports a change 25 seconds to about 2 minutes after it is sent. The integration shows the new value right away, then checks every 15 seconds for up to 3 minutes. If the radiator still reports something else after that, the reported state is shown again and a warning is logged.
- **The newest command wins.** If you change the temperature and then pick a mode within a few seconds, the pending temperature is dropped so it can't undo the new mode.
- **Absences end on their own.** At the end time, the radiator goes back to its previous mode. A thermostat temperature change (override, mode 8) also ends a running absence.
- **Overrides don't last forever.** A manual override has been seen ending at midnight, ended by the GoodHome cloud.
- **Presence sensor.** With the presence sensor on, a radiator following its schedule switches to eco (mode 30) after 20 minutes with nobody in the room, and back as soon as someone comes in.
- **Times from the cloud.** The GoodHome cloud sends local times labelled as UTC. The integration reads them as local time, so `override_time`, `holiday_timeout` and the absence end sensor show the real time.
- **The schedule itself** is set in the GoodHome app: the cloud doesn't expose it.

## 📐 Blueprints

Ready-made automations: click a button to import one into your Home Assistant, then create an automation from it in **Settings** → **Automations & scenes** → **Blueprints**.

| Blueprint | What it does | Import |
|-----------|--------------|--------|
| **Short absence when nobody is home** | When the home zone has been empty for a while (15 minutes by default), the chosen radiators go into short absence for a set time (8 hours by default, 1 hour to 3 days) | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fthmsbly%2FGoodhome_HomeAssistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fgoodhome%2Fabsence_when_nobody_home.yaml) |
| **End absences when someone comes home** | When the first person comes back, radiators in an absence go back to their schedule. The others keep their mode | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fthmsbly%2FGoodhome_HomeAssistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fgoodhome%2Fend_absences_on_arrival.yaml) |
| **Long absence for calendar holidays** | When a calendar event whose title contains a keyword (`Holidays` by default) starts, the radiators go into long absence until the event ends, minus a preheat time (3 hours by default) so the house is warm on your return | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fthmsbly%2FGoodhome_HomeAssistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fgoodhome%2Fholidays_from_calendar.yaml) |

The first two work best together: the radiators drop to eco when everybody leaves, and go back to their schedule as soon as someone returns. The zone counts the people (person entities) who are home, located for example by the Companion app on their phone.

For the holidays blueprint, all-day events work too: an event from the 20th to the 26th ends at midnight between the 26th and the 27th, so the absence ends at 21:00 on the 26th with 3 hours of preheat. The event must end within a year, and last longer than the preheat time: otherwise `goodhome.set_long_absence` refuses the end date, the radiators keep their mode and the automation's trace shows the error.

The blueprint files are in [`blueprints/automation/goodhome`](blueprints/automation/goodhome).

## 🤖 Automation examples

### Short absence when everybody leaves

```yaml
automation:
  - alias: "Radiators: absence when nobody is home"
    triggers:
      - trigger: state
        entity_id: zone.home
        to: "0"
        for: "00:15:00"
    actions:
      - action: goodhome.set_short_absence
        target:
          entity_id:
            - climate.living_room
            - climate.bedroom
        data:
          duration:
            hours: 12
```

### End the absences when someone comes home

Radiators in an absence go back to their schedule; the others keep their mode.

```yaml
automation:
  - alias: "Radiators: end the absences on arrival"
    triggers:
      - trigger: state
        entity_id: zone.home
        from: "0"
    actions:
      - action: goodhome.end_absence
        target:
          entity_id:
            - climate.living_room
            - climate.bedroom
```

### Notify when a radiator reports a fault

```yaml
automation:
  - alias: "Radiators: fault"
    triggers:
      - trigger: state
        entity_id: binary_sensor.living_room_problem
        to: "on"
    actions:
      - action: notify.notify
        data:
          message: >
            {{ state_attr('climate.living_room', 'friendly_name') }} reports fault
            {{ state_attr('binary_sensor.living_room_problem', 'fault_code') }}
```

## 🔌 Energy tracking

`sensor.<radiator>_power_consumption` estimates the power draw:

`power (W) = duty cycle (%) / 100 × rated power (W)`

The rated power is read from the end of the model name (`DLRIRFH1800` = 1800 W). If your model name doesn't end with the power, set it in the [options](#options); otherwise the sensor stays unknown rather than showing a false 0 W. The `power_watts` and `power_source` attributes of the device information sensor show which power is used.

For the **Energy dashboard**, turn the power into energy with an **Integral** helper (**Settings** → **Devices & services** → **Helpers** → **Create helper** → **Integral sensor**), with the left method and the `k` prefix. Or in YAML:

```yaml
sensor:
  - platform: integration
    source: sensor.living_room_power_consumption
    name: "Living room heating energy"
    unit_prefix: k
    round: 2
    method: left
```

Then add that sensor to the Energy dashboard. This is an estimate: the duty cycle is read at each poll.

## 🐛 Troubleshooting

### A change doesn't seem to apply
Wait 2 minutes: the GoodHome cloud often takes that long to report it. The integration keeps showing the new value for up to 3 minutes. If the old value comes back after that, check the radiator's connectivity sensor and the logs.

### An absence ended early
A temperature change on the thermostat (from a dashboard, an automation or a voice assistant) sends an override, which ends the absence. Start the absence again with `goodhome.set_short_absence` or `goodhome.set_long_absence`.

### The mode selector shows "unknown"
The radiator reports a mode the integration doesn't know (see [Unknown modes](#unknown-modes)). The raw number is in the `target_mode_value` attribute.

### "Cannot be selected" when picking a mode
`eco_auto_absence` and `auto_frost` are set by the radiator itself. Pick `default` or set the thermostat to **Auto** to go back to the schedule.

### "A long absence needs an end date"
The radiator has no future long absence end. Use `goodhome.set_long_absence` with an `until` date.

### Entities are unavailable
The radiator is offline, or the GoodHome cloud can't be reached. Check the radiator in the GoodHome app. The integration retries at each poll.

### Entities don't show up
Check that the integration is loaded in **Settings** → **Devices & services**, and look at **Settings** → **System** → **Logs**. If the cloud failed at startup, Home Assistant retries on its own.

### A radiator removed from the app is still listed
Its entities become unavailable. To remove it: device page → **⋮** menu → **Delete**. This only works for a radiator that is no longer on the GoodHome account.

### Debug logs

```yaml
logger:
  default: info
  logs:
    custom_components.goodhome: debug
```

Or temporarily: **Settings** → **Devices & services** → **GoodHome** → **⋮** → **Enable debug logging**.

### Reporting a problem
Open an issue on [GitHub](https://github.com/thmsbly/Goodhome_HomeAssistant/issues) and attach the diagnostics: **Settings** → **Devices & services** → **GoodHome** → **⋮** menu → **Download diagnostics**. Email, password, tokens, account identifiers, network identifiers (MAC, IP, Wi-Fi name), location and device codes are removed, but read the file before sharing it.

## ⚙️ How it works

- **Login**: email and password over the GoodHome Socket.io endpoint. The token is refreshed on its own; if GoodHome rejects the password, Home Assistant asks for a new one.
- **Reading**: the radiator list and states come from the GoodHome REST API (v1) at each poll. ETag / HTTP 304 answers avoid downloading unchanged data.
- **Commands**: `PATCH /v1/devices/{id}/state` with the parameters to change (e.g. `targetMode`, `overrideTime`). A temperature change sends `overrideTemp` with mode 8 (override). Commands go out one at a time, in order.
- **Safety**: requests don't follow HTTP redirects, each call gives up after 30 seconds (not counting the wait for the call before it), and the token, the account id and the session id never appear in logs or diagnostics.
- **Mode codes**: the mode numbers and the HVAC mode logic follow [ESPHome_GoodHome](https://github.com/Benichou34/ESPHome_GoodHome), which documents the radiator protocol.

## 🤝 Contributing

Issues and pull requests are welcome.

### Tests

The tests use [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component) and run on Linux, like Home Assistant:

```bash
pip install -r requirements_test.txt
pytest
```

On every push and pull request, GitHub Actions runs:

- the tests, three times:
  - with the Home Assistant version pinned in `requirements_test.txt`, measuring coverage (the job fails below 95 %)
  - with the oldest Home Assistant the integration supports, 2024.11 (`ci/oldest/requirements.txt`, Python 3.12)
  - with the newest test kit (`ci/latest/requirements.txt`, Python 3.14)
- [ruff](https://docs.astral.sh/ruff/) (lint and import order, configured in `pyproject.toml`; `pre-commit install` runs it before each commit)
- [mypy](https://mypy.readthedocs.io/) (type check against Home Assistant's own type hints, configured in `pyproject.toml`): catches calls that no longer match Home Assistant's API before the tests run. Locally: `pip install -r ci/typing/requirements.txt` in the test environment, then `mypy`
- `hassfest` (Home Assistant's validation) and the HACS validation

Pushing a `vX.Y.Z` tag that matches the version in `manifest.json` publishes a GitHub release, with that version's notes from the changelog. HACS installs releases.

See [CHANGELOG.md](CHANGELOG.md) for the changes in each version.

## 📄 License

MIT, see [LICENSE](LICENSE).

## 👏 Thanks

- [K0n3k](https://github.com/K0n3k/Goodhome_HomeAssistant), who wrote the original integration
- [ESPHome_GoodHome](https://github.com/Benichou34/ESPHome_GoodHome), for documenting the radiator protocol
- The Home Assistant community
