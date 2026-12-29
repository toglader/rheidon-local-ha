"""Constants for the Rheidon local (OCPP) integration."""

DOMAIN = "rheidon_local"

CONF_PORT = "port"
CONF_ID_TAG = "id_tag"
CONF_CONNECTOR = "connector"
CONF_RELAY = "relay_enabled"
CONF_RELAY_URL = "relay_url"
CONF_CHARGER_IP = "charger_ip"

DEFAULT_PORT = 7073
DEFAULT_ID_TAG = ""
DEFAULT_CONNECTOR = 1
DEFAULT_CHARGER_IP = ""
DEFAULT_RELAY_URL = "ws://8.211.24.170:7073/ws/CentralSystemService"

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
