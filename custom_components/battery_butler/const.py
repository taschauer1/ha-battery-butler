"""Constants of the "Battery butler" integration."""

DOMAIN = "battery_butler"
STORAGE_KEY = "battery_butler"
STORAGE_VERSION = 1
SIGNAL_UPDATED = "battery_butler_updated"

CONF_LABEL = "label"
CONF_NOTIFY = "notify"
CONF_WEEKDAY = "weekday"
CONF_TIME = "time"
CONF_HORIZON = "horizon_days"
CONF_DEVICES = "devices"
CONF_DEVICE = "device"
CONF_TYPE = "type"
CONF_COUNT = "count"

DEFAULT_LABEL = "battery"
DEFAULT_WEEKDAY = "0"  # Monday
DEFAULT_TIME = "08:00:00"
DEFAULT_HORIZON = 28

WEEKDAYS = ["0", "1", "2", "3", "4", "5", "6"]

SERVICE_REPLACED = "battery_replaced"
SERVICE_SEND = "send_shopping_list"
