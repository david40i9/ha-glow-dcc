"""Optionally add this integration's statistics to the Energy dashboard.

Home Assistant's Energy dashboard settings are not a published interface for
custom integrations, so this is deliberately cautious:

* it only ever *adds* sources, and only when the dashboard has no grid and no
  gas source yet (so it can never double-count, or change, an existing setup);
* the new sources are checked against Home Assistant's own schema first;
* if anything is unfamiliar or fails, nothing is changed and the caller shows
  the step-by-step instructions instead.

Home Assistant 2027.1 changed how the settings are stored (``sources`` with a
``resource`` and ``type``, in place of ``energy_sources``), so both layouts are
handled.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Final, NamedTuple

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


def _is_grid_or_gas(source: Any) -> bool:
    """Whether a saved source is a grid or gas meter, in either layout.

    Before Home Assistant 2027.1 a source has ``type`` "grid" or "gas". From
    2027.1 it has a ``resource`` ("electricity", "gas", ...) and ``type``
    "meter"."""
    if not isinstance(source, dict):
        return False
    kind = source.get("type")
    if "resource" in source:
        return kind == "meter" and source.get("resource") in ("electricity", "gas")
    return kind in ("grid", "gas")


class _Layout(NamedTuple):
    """Where the dashboard keeps its sources, and how to write new ones."""

    key: str
    schema: Callable[[Any], Any]
    convert: Callable[[dict[str, Any]], dict[str, Any]]


def _layout() -> _Layout:
    """The layout of the installed Home Assistant's Energy dashboard settings.

    2027.1 renamed ``energy_sources`` to ``sources`` and moved the schema that
    checks them to the energy integration's ``resources`` module."""
    from homeassistant.components.energy import data

    if "sources" in data.EnergyManager.default_preferences():
        from homeassistant.components.energy import (  # type: ignore[attr-defined,unused-ignore]
            resources,
        )

        convert = getattr(data, "source_from_legacy")  # noqa: B009
        return _Layout("sources", resources.ENERGY_SOURCE_SCHEMA, convert)
    return _Layout("energy_sources", data.ENERGY_SOURCE_SCHEMA, lambda source: source)


async def async_energy_status(hass: HomeAssistant) -> str | None:
    """Whether the Energy dashboard uses these statistics ("ours"), something
    else for grid or gas ("other"), or neither yet ("none"). None if unknown."""
    try:
        from homeassistant.components.energy.data import async_get_manager

        layout = _layout()
        manager = await async_get_manager(hass)
        data: Any = manager.data or {}
        used = [s for s in data.get(layout.key, []) if _is_grid_or_gas(s)]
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
        from homeassistant.components.energy.data import async_get_manager

        new = build_sources(entities, options)
        if not new:
            return UNAVAILABLE
        layout = _layout()
        manager = await async_get_manager(hass)
        data: Any = manager.data or {}
        existing: list[Any] = list(data.get(layout.key, []))
        if any(_is_grid_or_gas(source) for source in existing):
            return ALREADY_SET_UP
        sources = layout.schema([*existing, *(layout.convert(dict(s)) for s in new)])
        update: Any = {layout.key: sources}
        await manager.async_update(update)
    except Exception:
        _LOGGER.exception("Could not add the statistics to the Energy dashboard")
        return UNAVAILABLE
    return ADDED
