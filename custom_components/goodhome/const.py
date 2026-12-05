"""Constants for GoodHome integration."""

DOMAIN = "goodhome"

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
