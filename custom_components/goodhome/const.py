"""Constants for GoodHome integration."""
from datetime import timedelta

DOMAIN = "goodhome"

# Absences: the radiator keeps the mode until an end time it stores itself
SHORT_ABSENCE_MODE = 12  # Until overrideTime
LONG_ABSENCE_MODE = 5  # Until holidayTimeout
ABSENCE_MODES = frozenset({SHORT_ABSENCE_MODE, LONG_ABSENCE_MODE})
# Same limits as the GoodHome app's short absence (1 hour to 3 days)
MIN_SHORT_ABSENCE = timedelta(hours=1)
MAX_SHORT_ABSENCE = timedelta(days=3)
# The thermostat's Away preset and the selector's short absence carry no duration
DEFAULT_SHORT_ABSENCE = timedelta(hours=8)
MAX_LONG_ABSENCE = timedelta(days=365)

# targetMode values of a radiator following its schedule; the period decides
# which one it reports: 60 comfort, 61 eco, 4 eco at frost temperature,
# 30 eco after no presence. Sending 60 during an eco period: a live radiator
# went back to its schedule and reported 61.
SCHEDULE_TARGET_MODES = frozenset({4, 30, 60, 61})

# Confirmation polling
# Matches HA's minimum delay between two requested refreshes (10 s):
# at 5 s, every other check read the same data again.
# The cloud can take 1.5-2 min to report a command (seen on live radiators:
# 96-108 s), so wait up to 3 min before showing the reported state again.
POLLING_MAX_ATTEMPTS = 12  # Maximum number of checks (12 × 15 s = 3 min)
POLLING_INTERVAL = 15  # Seconds between checks
DEBOUNCE_DELAY = 3  # Seconds to wait before sending a temperature change

# Options (the integration's "Configure" button)
CONF_SCAN_INTERVAL = "scan_interval"
DEFAULT_SCAN_INTERVAL = 60  # seconds
MIN_SCAN_INTERVAL = 30
MAX_SCAN_INTERVAL = 3600
CONF_POWER_OVERRIDES = "power_overrides"  # {device_id: power in W}
MAX_POWER = 10000  # W
