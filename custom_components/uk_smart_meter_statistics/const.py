"""Constants for the UK Smart Meter Statistics integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "uk_smart_meter_statistics"

API_BASE_URL: Final = "https://api.glowmarkt.com/api/v0-1"

# The public application ID for the Bright app, published in Glowmarkt's
# "Data retrieval for individual users" guide (v1.8, April 2026). It is not a
# secret: it identifies the app, not the user.
BRIGHT_APPLICATION_ID: Final = "b0f1b774-a586-4f72-9edd-27ead8aa7a8d"

# Resource classifiers we understand. Cost resources report pence.
CLASSIFIER_ELEC_IMPORT: Final = "electricity.consumption"
CLASSIFIER_ELEC_IMPORT_COST: Final = "electricity.consumption.cost"
CLASSIFIER_ELEC_EXPORT: Final = "electricity.export"
CLASSIFIER_GAS: Final = "gas.consumption"
CLASSIFIER_GAS_COST: Final = "gas.consumption.cost"

SUPPORTED_CLASSIFIERS: Final = frozenset(
    {
        CLASSIFIER_ELEC_IMPORT,
        CLASSIFIER_ELEC_IMPORT_COST,
        CLASSIFIER_ELEC_EXPORT,
        CLASSIFIER_GAS,
        CLASSIFIER_GAS_COST,
    }
)

# Largest window of half-hourly readings per request (guide, page 11).
# Asking for more returns HTTP 400.
MAX_READINGS_WINDOW: Final = timedelta(days=10)

# Options key: ids of properties the user chose to leave out (e.g. an old address).
OPT_IGNORED: Final = "ignored_properties"

# Devices and statistics start with this, so their names (and the entity IDs
# made from them) can't be mixed up with other Glow integrations, which name
# everything after the Bright property ("DCC Sourced ...").
NAME_PREFIX: Final = "Smart meter"


def device_name(property_name: str | None) -> str:
    """Device name for a Bright property, e.g. 'Smart meter - DCC Sourced'."""
    return f"{NAME_PREFIX} - {property_name}" if property_name else NAME_PREFIX


# Set in a new entry's data by the setup form so the welcome note is shown once.
DATA_WELCOME: Final = "show_welcome"

# Options key: how many days back to re-check for gaps once a day (0 = off).
OPT_RECHECK_DAYS: Final = "recheck_days"
RECHECK_CHOICES: Final = (0, 30, 90, 365)
DEFAULT_RECHECK_DAYS: Final = 30

# Set in a new entry's data when the user asked to add the statistics to the Energy dashboard.
DATA_ADD_ENERGY: Final = "add_to_energy"

# Options key: show the "UK Smart meter" page in the sidebar (on unless turned off).
OPT_SHOW_PANEL: Final = "show_panel"

# Ask Glowmarkt to fetch new readings on each half hour, then poll a few
# minutes later, when they are most likely to have arrived.
CATCHUP_MINUTES: Final = (0, 30)
POLL_MINUTES: Final = (7, 37)
