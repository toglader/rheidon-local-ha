"""Constants for the Rheidon local (OCPP) integration."""

DOMAIN = "rheidon_local"

CONF_PORT = "port"
CONF_ID_TAG = "id_tag"
CONF_CONNECTOR = "connector"

DEFAULT_PORT = 7073
DEFAULT_ID_TAG = ""
DEFAULT_CONNECTOR = 1

POLL_INTERVAL = 10  # seconds

CURRENT_MIN = 6
CURRENT_MAX = 16

CHARGE_MODES = ("ECO", "MAX", "Manual", "Plug Now")

MAX_SCHEDULES = 10
CONF_SCHEDULES = "schedules"

WEEKDAYS = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]

PLATFORMS = [
    "sensor",
    "binary_sensor",
    "number",
    "select",
    "button",
]
