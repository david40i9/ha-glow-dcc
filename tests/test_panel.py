"""The "Smart meter" sidebar page: when it is shown, and what it shows."""

from __future__ import annotations

from typing import Any

from homeassistant.components import frontend
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant_custom_component.typing import WebSocketGenerator

from custom_components.uk_smart_meter_statistics.const import DOMAIN
from custom_components.uk_smart_meter_statistics.panel import (
    PANEL_JS,
    PANEL_URL_PATH,
    WEBCOMPONENT,
    async_hide_panel_unless_wanted,
    panel_layout,
)

from .helpers import ACCOUNT_ID, mock_account, no_data

ELEC = "00000000-0000-4000-8000-000000000004"
ELEC_COST = "00000000-0000-4000-8000-000000000002"


async def _setup(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    options: dict[str, Any] | None = None,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT_ID,
        data={CONF_USERNAME: "user@example.com", CONF_PASSWORD: "not-a-real-password"},
        options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


def _all_cards(card: dict[str, Any]) -> list[dict[str, Any]]:
    """A card and every card inside it."""
    found = [card]
    for inner in card.get("cards", []):
        found.extend(_all_cards(inner))
    return found


async def test_page_is_in_the_sidebar_and_goes_on_unload(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    entry = await _setup(hass, aioclient_mock)

    panel = hass.data[frontend.DATA_PANELS][PANEL_URL_PATH]
    assert panel.sidebar_title == "Smart meter"
    custom = panel.config["_panel_custom"]
    assert custom["name"] == WEBCOMPONENT
    # The file's hash is in the address, so an update isn't hidden by a cache.
    assert custom["module_url"].startswith(f"/{DOMAIN}/panel.js?v=")
    assert PANEL_JS.is_file()

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not frontend.async_panel_exists(hass, PANEL_URL_PATH)


async def test_page_can_be_turned_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    await _setup(hass, aioclient_mock, options={"show_panel": False})
    assert not frontend.async_panel_exists(hass, PANEL_URL_PATH)


async def test_page_stays_while_another_account_shows_it(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    first = await _setup(hass, aioclient_mock)
    # A second account that is loaded and shows the page (its setup isn't needed here).
    second = MockConfigEntry(domain=DOMAIN, unique_id="another-account", options={})
    second.add_to_hass(hass)
    second.mock_state(hass, ConfigEntryState.LOADED)

    assert await hass.config_entries.async_unload(first.entry_id)
    assert frontend.async_panel_exists(hass, PANEL_URL_PATH)

    second.mock_state(hass, ConfigEntryState.NOT_LOADED)
    async_hide_panel_unless_wanted(hass, second)
    assert not frontend.async_panel_exists(hass, PANEL_URL_PATH)


async def test_layout_has_a_stack_per_meter_with_real_entities(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    await _setup(hass, aioclient_mock)

    layout = panel_layout(hass)
    titles = [p["title"] for p in layout["properties"]]
    assert titles == ["Smart meter - DCC Sourced", "Smart meter - DCC Sourced (old)"]

    first = layout["properties"][0]
    headings = [c["cards"][0]["heading"] for c in first["cards"]]
    assert headings == ["Electricity import", "Gas"]

    elec = _all_cards(first["cards"][0])
    tiles = {c["name"]: c["entity"] for c in elec if c["type"] == "tile"}
    # Every tile points at an entity that exists.
    assert all(hass.states.get(entity_id) is not None for entity_id in tiles.values())
    assert {"Today", "Yesterday", "Cost today", "Unit rate", "No new data"} <= set(tiles)
    assert "Meter reading (estimated)" in tiles

    graphs = [c for c in elec if c["type"] == "statistics-graph"]
    assert [g["entities"][0] for g in graphs] == [
        f"{DOMAIN}:electricity_import_{ELEC.replace('-', '_')}",
        f"{DOMAIN}:electricity_import_{ELEC.replace('-', '_')}",
        f"{DOMAIN}:electricity_import_cost_{ELEC_COST.replace('-', '_')}",
    ]

    gas = _all_cards(first["cards"][1])
    gas_tiles = {c["name"] for c in gas if c["type"] == "tile"}
    # Gas meters read in cubic metres, so there is no estimated reading for gas.
    assert "Meter reading (estimated)" not in gas_tiles


async def test_disabled_entities_are_left_out(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    entry = await _setup(hass, aioclient_mock)
    registry = er.async_get(hass)
    today = next(
        e.entity_id
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.unique_id.endswith("_electricity_import_usage_today")
    )
    registry.async_update_entity(today, disabled_by=er.RegistryEntryDisabler.USER)

    elec = _all_cards(panel_layout(hass)["properties"][0]["cards"][0])
    assert today not in {c.get("entity") for c in elec}


async def test_page_asks_for_its_layout_over_the_websocket(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    hass_ws_client: WebSocketGenerator,
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    await _setup(hass, aioclient_mock)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"{DOMAIN}/panel"})
    reply = await client.receive_json()
    assert reply["success"]
    assert reply["result"] == panel_layout(hass)
