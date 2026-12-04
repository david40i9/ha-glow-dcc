"""Diagnostics download, with the login and identifiers removed."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import GlowConfigEntry
from .const import OPT_IGNORED

TO_REDACT = {CONF_USERNAME, CONF_PASSWORD}
# Property IDs the user chose to ignore are real Bright identifiers.
OPTIONS_TO_REDACT = {OPT_IGNORED}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GlowConfigEntry
) -> dict[str, Any]:
    """Return what the integration found, safe to share in a bug report."""
    data = entry.runtime_data
    expires = data.client.token_expires
    return {
        "entry": {
            "version": entry.version,
            "minor_version": entry.minor_version,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
        },
        "token_expires": expires.isoformat() if expires else None,
        "options": async_redact_data(dict(entry.options), OPTIONS_TO_REDACT),
        "last_import": data.importer.last_success.isoformat()
        if data.importer.last_success
        else None,
        # A list, not keyed by meter: two properties can have the same meter,
        # and property IDs are left out.
        "cost_checks": [
            {
                "meter": meter,
                "days": [
                    {
                        "day": check.day.isoformat(),
                        "glow_gbp": round(check.glow_gbp, 4),
                        "tariff_gbp": round(check.tariff_gbp, 4),
                        "disagrees": check.disagrees,
                    }
                    for check in checks
                ],
            }
            for (_ve, meter), checks in data.importer.cost_checks.items()
        ],
        "meters": [
            {
                "meter": key,
                "latest_data": summary.latest.isoformat() if summary.latest else None,
                "days": sorted(day.isoformat() for day in summary.usage),
                "your_tariff_periods": len(summary.periods),
                "meter_reading_set": summary.meter_reading is not None,
                "glow_rate_windows": len(summary.glow_tariff.windows)
                if summary.glow_tariff
                else None,
            }
            for (_ve, key), summary in data.importer.summaries.items()
        ],
        "properties": [
            {
                "resources": [
                    {"classifier": r.classifier, "unit": r.base_unit} for r in entity.resources
                ],
            }
            for entity in data.virtual_entities
        ],
    }
