"""Adding the statistics to the Energy dashboard: only to an empty one, only safely."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from homeassistant.components.energy.data import async_get_manager
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.uk_smart_meter_statistics.api import VirtualEntity, _parse_resource
from custom_components.uk_smart_meter_statistics.const import DOMAIN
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


# Home Assistant 2027.1 stores the settings as "sources", each with a resource
# and a type, and moved the schema. The tests here run on an older Home
# Assistant, so they stand in for that layout; it was also checked by hand
# against 2027.1.0b0.


class _NewManager:
    """An Energy dashboard manager in the 2027.1 layout."""

    def __init__(self, sources: list[dict[str, Any]]) -> None:
        self.data: dict[str, Any] = {"sources": sources, "devices": [], "fixed_costs": []}
        self.updates: list[dict[str, Any]] = []

    async def async_update(self, update: dict[str, Any]) -> None:
        self.updates.append(update)
        self.data = {**self.data, **update}


def _new_layout() -> Any:
    from custom_components.uk_smart_meter_statistics import energy

    def convert(source: dict[str, Any]) -> dict[str, Any]:
        resource = "electricity" if source["type"] == "grid" else source["type"]
        return {**source, "resource": resource, "type": "meter"}

    return energy._Layout("sources", list, convert)


def _patched(manager: _NewManager) -> Any:
    async def get_manager(hass: HomeAssistant) -> _NewManager:
        return manager

    return (
        patch("homeassistant.components.energy.data.async_get_manager", get_manager),
        patch("custom_components.uk_smart_meter_statistics.energy._layout", _new_layout),
    )


async def test_reads_the_new_layout(hass: HomeAssistant) -> None:
    from custom_components.uk_smart_meter_statistics.energy import async_energy_status

    ours = {"resource": "gas", "type": "meter", "stat_energy_from": f"{DOMAIN}:gas_x"}
    other = {"resource": "electricity", "type": "meter", "stat_energy_from": "sensor.grid"}
    solar = {"resource": "electricity", "type": "production", "stat_energy_from": "sensor.pv"}
    for sources, expected in (([ours], "ours"), ([other], "other"), ([solar], "none")):
        first, second = _patched(_NewManager(sources))
        with first, second:
            assert await async_energy_status(hass) == expected


async def test_adds_in_the_new_layout(hass: HomeAssistant) -> None:
    solar = {"resource": "electricity", "type": "production", "stat_energy_from": "sensor.pv"}
    manager = _NewManager([solar])
    first, second = _patched(manager)
    with first, second:
        assert await async_add_to_energy_dashboard(hass, _entities(), {}) == ADDED
    [update] = manager.updates
    assert list(update) == ["sources"]
    assert [(s["resource"], s["type"]) for s in update["sources"]] == [
        ("electricity", "production"),
        ("electricity", "meter"),
        ("gas", "meter"),
    ]


async def test_new_layout_with_a_grid_meter_is_left_alone(hass: HomeAssistant) -> None:
    grid = {"resource": "electricity", "type": "meter", "stat_energy_from": "sensor.grid"}
    manager = _NewManager([grid])
    first, second = _patched(manager)
    with first, second:
        assert await async_add_to_energy_dashboard(hass, _entities(), {}) == ALREADY_SET_UP
    assert manager.updates == []
