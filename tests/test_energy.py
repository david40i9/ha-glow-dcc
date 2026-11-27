"""Adding the statistics to the Energy dashboard: only to an empty one, only safely."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from homeassistant.components.energy.data import async_get_manager
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.uk_smart_meter_statistics.api import VirtualEntity, _parse_resource
from custom_components.uk_smart_meter_statistics.energy import (
    ADDED,
    ALREADY_SET_UP,
    UNAVAILABLE,
    async_add_to_energy_dashboard,
    build_sources,
)

from .conftest import load_fixture


def _entities() -> list[VirtualEntity]:
    raw = load_fixture("virtualentity_resources.json")["resources"]
    resources = tuple(r for r in (_parse_resource(item) for item in raw) if r is not None)
    return [VirtualEntity(ve_id="ve-1", name="DCC Sourced", resources=resources)]


async def test_sources_use_the_first_property_and_its_cost_statistics() -> None:
    sources = build_sources(_entities(), {})
    assert [s["type"] for s in sources] == ["grid", "gas"]
    grid, gas = sources
    assert grid["stat_energy_from"].startswith("uk_smart_meter_statistics:electricity_import_")
    assert grid["stat_cost"].startswith("uk_smart_meter_statistics:electricity_import_cost_")
    assert gas["stat_energy_from"].startswith("uk_smart_meter_statistics:gas_")


async def test_adds_to_an_empty_dashboard(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "energy", {})
    assert await async_add_to_energy_dashboard(hass, _entities(), {}) == ADDED
    manager = await async_get_manager(hass)
    saved = manager.data["energy_sources"] if manager.data else []
    assert [s["type"] for s in saved] == ["grid", "gas"]


async def test_never_touches_a_dashboard_that_already_has_a_source(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "energy", {})
    manager = await async_get_manager(hass)
    existing: Any = [
        {
            "type": "gas",
            "stat_energy_from": "sensor.my_gas",
            "stat_cost": None,
            "entity_energy_price": None,
            "number_energy_price": None,
        }
    ]
    await manager.async_update({"energy_sources": existing})
    assert await async_add_to_energy_dashboard(hass, _entities(), {}) == ALREADY_SET_UP
    assert manager.data is not None
    assert manager.data["energy_sources"] == existing


async def test_failure_changes_nothing_and_says_so(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "energy", {})
    with patch(
        "homeassistant.components.energy.data.EnergyManager.async_update",
        side_effect=RuntimeError("changed upstream"),
    ):
        assert await async_add_to_energy_dashboard(hass, _entities(), {}) == UNAVAILABLE
    assert await async_add_to_energy_dashboard(hass, [], {}) == UNAVAILABLE
