"""The "Smart meter" sidebar page: when it is shown, and what it shows."""

from __future__ import annotations

from datetime import UTC, datetime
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
    next_poll,
    panel_layout,
    panel_status,
)

from .helpers import ACCOUNT_ID, FIRST_TIME, mock_account, no_data

ELEC = "00000000-0000-4000-8000-000000000004"
ELEC_COST = "00000000-0000-4000-8000-000000000002"
TARIFF = {
    "tariffs": {
        "electricity_import": [
            {
                "start": "2026-01-01",
                "standing_charge": 50.0,
                "unit_rate": 30.0,
                "offpeak_rate": 7.5,
                "offpeak_start": "23:00",
                "offpeak_end": "06:00",
            }
        ]
    }
}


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


async def test_page_is_in_the_sidebar_and_goes_on_unload(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    entry = await _setup(hass, aioclient_mock)

    panel = hass.data[frontend.DATA_PANELS][PANEL_URL_PATH]
    assert panel.sidebar_title == "UK Smart meter"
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


def _users_dashboard(hass: HomeAssistant) -> None:
    """A dashboard someone made, at the same address as the page."""
    frontend.async_register_built_in_panel(
        hass, "lovelace", sidebar_title="My dashboard", frontend_url_path=PANEL_URL_PATH
    )


async def test_page_address_is_specific() -> None:
    # "smart-meter" was too easy to pick for a dashboard of your own.
    assert PANEL_URL_PATH == "uk-smart-meter"


async def test_a_dashboard_at_the_same_address_is_left_alone(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    _users_dashboard(hass)
    entry = await _setup(hass, aioclient_mock)

    # The page isn't added over it.
    panel = hass.data[frontend.DATA_PANELS][PANEL_URL_PATH]
    assert panel.sidebar_title == "My dashboard"

    # Saving the options reloads the entry; the dashboard stays.
    hass.config_entries.async_update_entry(entry, options={"show_panel": True, "x": 1})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.data[frontend.DATA_PANELS][PANEL_URL_PATH].sidebar_title == "My dashboard"

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.data[frontend.DATA_PANELS][PANEL_URL_PATH].sidebar_title == "My dashboard"


async def test_a_dashboard_stays_when_the_page_is_turned_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    _users_dashboard(hass)
    entry = await _setup(hass, aioclient_mock, options={"show_panel": False})

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.data[frontend.DATA_PANELS][PANEL_URL_PATH].sidebar_title == "My dashboard"


async def test_page_comes_back_after_a_reload(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    entry = await _setup(hass, aioclient_mock)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.data[frontend.DATA_PANELS][PANEL_URL_PATH].sidebar_title == "UK Smart meter"


async def test_layout_lists_each_meter_with_its_entities_and_statistics(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    await _setup(hass, aioclient_mock, options=TARIFF)

    layout = panel_layout(hass)
    assert [p["title"] for p in layout["properties"]] == ["DCC Sourced", "DCC Sourced (old)"]
    first = layout["properties"][0]
    assert [m["title"] for m in first["meters"]] == ["Electricity import", "Gas"]

    elec, gas = first["meters"]
    # Every entity the page reads exists.
    assert all(hass.states.get(e) is not None for e in elec["entities"].values())
    assert {"usage_today", "usage_yesterday", "cost_yesterday", "unit_rate", "stale_data"} <= set(
        elec["entities"]
    )
    assert "meter_reading" in elec["entities"]
    # Gas meters read in cubic metres, so there is no estimated reading for gas.
    assert "meter_reading" not in gas["entities"]

    assert elec["usage_statistic"] == f"{DOMAIN}:electricity_import_{ELEC.replace('-', '_')}"
    assert (
        elec["cost_statistic"] == f"{DOMAIN}:electricity_import_cost_{ELEC_COST.replace('-', '_')}"
    )
    # The off-peak window, for colouring the charts by rate.
    assert elec["offpeak"] == [{"start": "2026-01-01", "from": "23:00", "to": "06:00"}]
    assert gas["offpeak"] == []


async def test_a_single_rate_period_ends_the_off_peak_split(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    two_rate = TARIFF["tariffs"]["electricity_import"][0]
    flat = {"start": "2026-12-01", "standing_charge": 50.0, "unit_rate": 20.0}
    await _setup(
        hass, aioclient_mock, options={"tariffs": {"electricity_import": [two_rate, flat]}}
    )
    elec = panel_layout(hass)["properties"][0]["meters"][0]
    assert elec["offpeak"] == [
        {"start": "2026-01-01", "from": "23:00", "to": "06:00"},
        {"start": "2026-12-01", "from": None, "to": None},
    ]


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

    elec = panel_layout(hass)["properties"][0]["meters"][0]
    assert "usage_today" not in elec["entities"]
    assert today not in elec["entities"].values()


async def test_page_asks_for_its_layout_and_status_over_the_websocket(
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

    await client.send_json_auto_id({"type": f"{DOMAIN}/status"})
    reply = await client.receive_json()
    assert reply["success"]
    assert reply["result"]["accounts"][0]["properties"] == ["DCC Sourced", "DCC Sourced (old)"]


async def test_status_shows_the_link_to_bright_and_the_log(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    await _setup(hass, aioclient_mock)

    account = panel_status(hass)["accounts"][0]
    assert account["last_success"] is not None
    assert account["last_error"] is None
    assert account["token_expires"] is not None
    assert {m["title"] for m in account["meters"]} == {"Electricity import", "Gas"}
    assert all(not m["refused"] for m in account["meters"])
    # The old, unverified consent that ran out in May is left out.
    assert [(c["kind"], c["verified"]) for c in account["consents"]] == [
        ("mpan", True),
        ("mprn", True),
    ]
    messages = [e["message"] for e in account["activity"]]
    # Newest first: the check after the start.
    assert messages[0] == "Checked Glowmarkt: no readings yet."
    assert messages[-1].startswith("Started")


async def test_a_failed_check_is_logged_and_shown(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    aioclient_mock.get(FIRST_TIME, status=503)
    await _setup(hass, aioclient_mock)

    account = panel_status(hass)["accounts"][0]
    assert account["last_success"] is None
    assert "HTTP 503" in account["last_error"]["message"]
    latest = account["activity"][0]
    assert latest["level"] == "warning"
    assert latest["message"].startswith("Couldn't get data from Glowmarkt")


def test_next_poll_is_the_next_fixed_minute() -> None:
    assert next_poll(datetime(2026, 12, 4, 17, 5, 30, tzinfo=UTC)) == datetime(
        2026, 12, 4, 17, 7, tzinfo=UTC
    )
    assert next_poll(datetime(2026, 12, 4, 17, 37, tzinfo=UTC)) == datetime(
        2026, 12, 4, 18, 7, tzinfo=UTC
    )
