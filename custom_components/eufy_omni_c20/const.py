"""Constants for the Eufy Omni C20 integration."""

from __future__ import annotations

DOMAIN = "eufy_omni_c20"
MODEL_C20 = "T2280"

CONF_COUNTRY = "country"
CONF_OPENUDID = "openudid"
CONF_SESSION = "session"

DEFAULT_COUNTRY = "US"
DEFAULT_APP_NAME = "eufy_mega"
DEFAULT_APP_VERSION = "6.0.41_26142"
DEFAULT_OS_VERSION = "36"
DEFAULT_PHONE_MODEL = "Pixel 8"

# Clean-line AIoT data point IDs (C20 / T2280)
DP_POWER = 151
DP_MODE_CTRL = 152
DP_WORK_STATUS = 153
DP_CLEAN_PARAM = 154
DP_SUCTION = 158
DP_BOOST_IQ = 159
DP_LOCATE = 160
DP_VOLUME = 161
DP_BATTERY = 163
DP_CLEAN_STATS = 167
DP_CONSUMABLES = 168
DP_DOCK = 173
DP_SETTINGS = 176
DP_ERROR_CODE = 177

PLATFORMS: tuple[str, ...] = (
    "vacuum",
    "button",
    "switch",
    "select",
    "sensor",
    "binary_sensor",
)
