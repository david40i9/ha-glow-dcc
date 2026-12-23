"""Optionally add this integration's statistics to the Energy dashboard.

Home Assistant's Energy dashboard settings are not a published interface for
custom integrations, so this is deliberately cautious:

* it only ever *adds* sources, and only when the dashboard has no grid and no
  gas source yet (so it can never double-count, or change, an existing setup);
* the new sources are checked against Home Assistant's own schema first;
* if anything is unfamiliar or fails, nothing is changed and the caller shows
  the step-by-step instructions instead.
"""

from __future__ import annotations

import logging
from typing import Any, Final

from homeassistant.core import HomeAssistant

from .api import VirtualEntity
from .const import DOMAIN
from .statistics import PAIRINGS, statistic_id
from .tariff import periods_from_options

_LOGGER = logging.getLogger(__name__)

ADDED: Final = "added"
ALREADY_SET_UP: Final = "already_set_up"
UNAVAILABLE: Final = "unavailable"


def build_sources(entities: list[VirtualEntity], options: dict[str, Any]) -> list[dict[str, Any]]:
    """The Energy dashboard sources for the first property's electricity and gas."""
    electricity, export_pairing, gas = PAIRINGS
    sources: list[dict[str, Any]] = []

    def stat_ids(entity: VirtualEntity, pairing: Any) -> tuple[str | None, str | None]:
        by_classifier = {r.classifier: r for r in entity.resources}
        usage = by_classifier.get(pairing.usage_classifier)
        if usage is None:
            return None, None
        cost = by_classifier.get(pairing.cost_classifier or "")
        cost_stat = None
        if pairing.cost is not None and (
            cost is not None or periods_from_options(options, pairing.usage.key)
        ):
            cost_stat = statistic_id(pairing.cost, (cost or usage).resource_id)
        return statistic_id(pairing.usage, usage.resource_id), cost_stat

    for entity in entities:
        imported, import_cost = stat_ids(entity, electricity)
        if imported is not None:
            exported, _ = stat_ids(entity, export_pairing)
            sources.append(
                {
                    "type": "grid",
                    "stat_energy_from": imported,
                    "stat_energy_to": exported,
                    "stat_cost": import_cost,
                    "stat_compensation": None,
                    "cost_adjustment_day": 0.0,
                }
            )
            break
    for entity in entities:
        used, gas_cost = stat_ids(entity, gas)
        if used is not None:
            sources.append({"type": "gas", "stat_energy_from": used, "stat_cost": gas_cost})
            break
    return sources


async def async_energy_status(hass: HomeAssistant) -> str | None:
    """Whether the Energy dashboard uses these statistics ("ours"), something
    else for grid or gas ("other"), or neither yet ("none"). None if unknown."""
    try:
        from homeassistant.components.energy.data import async_get_manager

        manager = await async_get_manager(hass)
        existing: list[Any] = list(manager.data["energy_sources"]) if manager.data else []
        used = [s for s in existing if s.get("type") in ("grid", "gas")]
        if any(str(s.get("stat_energy_from") or "").startswith(f"{DOMAIN}:") for s in used):
            return "ours"
        return "other" if used else "none"
    except Exception:
        _LOGGER.exception("Could not read the Energy dashboard's settings")
        return None


async def async_add_to_energy_dashboard(
    hass: HomeAssistant, entities: list[VirtualEntity], options: dict[str, Any]
) -> str:
    """Add grid and gas sources if the dashboard has neither. Returns the outcome."""
    try:
        from homeassistant.components.energy.data import (
            ENERGY_SOURCE_SCHEMA,
            async_get_manager,
        )

        new = build_sources(entities, options)
        if not new:
            return UNAVAILABLE
        manager = await async_get_manager(hass)
        existing: list[Any] = list(manager.data["energy_sources"]) if manager.data else []
        if any(source.get("type") in ("grid", "gas") for source in existing):
            return ALREADY_SET_UP
        sources = ENERGY_SOURCE_SCHEMA([*existing, *new])
        update: Any = {"energy_sources": sources}
        await manager.async_update(update)
    except Exception:
        _LOGGER.exception("Could not add the statistics to the Energy dashboard")
        return UNAVAILABLE
    return ADDED
