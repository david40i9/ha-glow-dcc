"""The Settings tab of the sidebar page: what it shows, and what it saves."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.components import frontend
from homeassistant.components.energy.data import async_get_manager
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockUser
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant_custom_component.typing import WebSocketGenerator

from custom_components.uk_smart_meter_statistics.api import Tariff
from custom_components.uk_smart_meter_statistics.const import DOMAIN
from custom_components.uk_smart_meter_statistics.panel import PANEL_URL_PATH, panel_status
from custom_components.uk_smart_meter_statistics.settings import SettingsError, check_period

from .helpers import ACCOUNT_ID, BASE, login_ok, mock_account, no_data

FLAT = {"start": "2026-01-01", "standing_charge": 50.0, "unit_rate": 30.0}
TWO_RATE = {**FLAT, "offpeak_rate": 7.5, "offpeak_start": "23:00", "offpeak_end": "06:00"}
FUTURE = {**FLAT, "start": "2099-01-01", "unit_rate": 28.0}


class Page:
    """Talks to the integration the way the page does."""

    def __init__(self, hass: HomeAssistant, entry: MockConfigEntry, client: Any) -> None:
        self.hass = hass
        self.entry = entry
        self.client = client

    async def send(self, command: str, **data: Any) -> dict[str, Any]:
        await self.client.send_json_auto_id({"type": f"{DOMAIN}/{command}", **data})
        reply: dict[str, Any] = await self.client.receive_json()
        return reply

    async def change(self, command: str, **data: Any) -> dict[str, Any]:
        reply = await self.send(f"settings/{command}", entry_id=self.entry.entry_id, **data)
        await self.hass.async_block_till_done(wait_background_tasks=True)
        return reply

    async def account(self) -> dict[str, Any]:
        reply = await self.send("settings")
        assert reply["success"], reply
        account: dict[str, Any] = reply["result"]["accounts"][0]
        return account


@pytest.fixture
async def page(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    hass_ws_client: WebSocketGenerator,
) -> Page:
    """The page, with one account set up and no readings yet."""
    # Before the page connects: Home Assistant's web server can't be added to after that.
    assert await async_setup_component(hass, "energy", {})
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="user@example.com",
        unique_id=ACCOUNT_ID,
        data={CONF_USERNAME: "user@example.com", CONF_PASSWORD: "not-a-real-password"},
        options={"recheck_days": 30},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return Page(hass, entry, await hass_ws_client(hass))


async def test_shows_every_setting_but_never_the_password(page: Page) -> None:
    reply = await page.send("settings")
    assert "not-a-real-password" not in str(reply)
    assert reply["result"]["recheck_choices"] == [0, 30, 90, 365]
    account = reply["result"]["accounts"][0]
    assert account["username"] == "user@example.com"
    assert (account["loaded"], account["busy"]) == (True, False)
    assert (account["recheck_days"], account["show_panel"]) == (30, True)
    assert [m["key"] for m in account["meters"]] == ["electricity_import", "gas"]
    assert all(m["source"] == "glow" and m["periods"] == [] for m in account["meters"])
    # What the live estimate adds up.
    assert account["meters"][0]["statistics"][0]["usage"].startswith(f"{DOMAIN}:")
    assert [p["name"] for p in account["properties"]] == ["DCC Sourced", "DCC Sourced (old)"]
    assert account["readings"][0]["reading"] is None


async def test_offers_glowmarkts_flat_tariff_as_a_start(page: Page) -> None:
    summaries = page.entry.runtime_data.importer.summaries
    summary = next(s for (_ve, key), s in summaries.items() if key == "gas")
    summary.glow_tariff = Tariff(standing_charge=31.0, rate=6.3)
    gas = (await page.account())["meters"][1]
    assert gas["glow"] == {"unit_rate": 6.3, "standing_charge": 31.0}


@pytest.mark.parametrize("command", ["settings", "tariff", "options", "login", "energy"])
async def test_only_for_administrators(page: Page, hass_admin_user: MockUser, command: str) -> None:
    hass_admin_user.groups = []
    extra: dict[str, Any] = {
        "settings": {},
        "tariff": {"meter": "gas", "period": FLAT},
        "options": {"changes": {"show_panel": False}},
        "login": {"username": "user@example.com", "password": "x"},
        "energy": {},
    }[command]
    if command == "settings":
        reply = await page.send("settings")
    else:
        reply = await page.change(command, **extra)
    assert reply["error"]["code"] == "unauthorized"
    assert page.entry.options == {"recheck_days": 30}


async def test_a_future_price_is_saved_straight_away(page: Page) -> None:
    before = page.entry.runtime_data
    reply = await page.change("tariff", meter="gas", period=FLAT, reprice="from")
    assert reply["result"] == {"saved": True}
    reply = await page.change("tariff", meter="gas", period=FUTURE)
    assert reply["result"] == {"saved": True}
    assert page.entry.options["tariffs"]["gas"] == [FLAT, FUTURE]
    assert page.entry.options["recheck_days"] == 30  # the other options stay
    # It was reloaded, with the page still there and the log carried over.
    assert page.entry.state is ConfigEntryState.LOADED
    assert page.entry.runtime_data is not before
    messages = [e["message"] for e in panel_status(page.hass)["accounts"][0]["activity"]]
    assert "Settings changed: gas tariff added." in messages


async def test_a_change_to_past_days_asks_first(page: Page) -> None:
    await page.change("tariff", meter="gas", period=FLAT, reprice="from")
    later = {**FLAT, "start": "2026-02-01", "unit_rate": 20.0}

    reply = await page.change("tariff", meter="gas", period=later)
    assert reply["result"] == {
        "saved": False,
        "reprice": {"since": "2026-02-01", "rebuild": False},
    }
    assert page.entry.options["tariffs"]["gas"] == [FLAT]

    importer = page.entry.runtime_data.importer
    with patch.object(importer, "async_options_changed", autospec=True) as changed:
        reply = await page.change("tariff", meter="gas", period=later, reprice="keep")
    assert reply["result"] == {"saved": True}
    assert importer.reprice_mode == "keep"
    changed.assert_awaited_once()
    assert page.entry.options["tariffs"]["gas"] == [FLAT, later]


async def test_edit_and_remove_a_period(page: Page) -> None:
    await page.change("tariff", meter="electricity_import", period=FLAT, reprice="from")
    await page.change("options", changes={"cost_source": {"electricity_import": "tariff"}})
    reply = await page.change(
        "options", changes={"cost_source": {"electricity_import": "tariff"}}, reprice="from"
    )
    assert reply["result"]["saved"]

    moved = {**TWO_RATE, "start": "2026-01-05"}
    await page.change(
        "tariff",
        meter="electricity_import",
        period=moved,
        replaces="2026-01-01",
        reprice="from",
    )
    assert page.entry.options["tariffs"]["electricity_import"] == [moved]

    # Removing the last one goes back to Glowmarkt's cost.
    await page.change("tariff", meter="electricity_import", replaces="2026-01-05", reprice="from")
    assert page.entry.options["tariffs"] == {}
    assert page.entry.options["cost_source"] == {}


async def test_tariff_changes_that_make_no_sense(page: Page) -> None:
    await page.change("tariff", meter="gas", period=FLAT, reprice="from")
    twice = await page.change("tariff", meter="gas", period=FLAT)
    assert "already starts on that day" in twice["error"]["message"]
    gone = await page.change("tariff", meter="gas", replaces="2020-01-01")
    assert "already gone" in gone["error"]["message"]
    source = await page.change("options", changes={"cost_source": {"electricity_import": "tariff"}})
    assert "Add your tariff" in source["error"]["message"]
    assert page.entry.options["tariffs"] == {"gas": [FLAT]}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"start": ""}, "Choose the day"),
        ({"unit_rate": None}, "unit rate as a number"),
        ({"unit_rate": True}, "unit rate as a number"),
        ({"unit_rate": float("nan")}, "unit rate as a number"),
        ({"standing_charge": -1}, "between 0 and 1000p"),
        ({"offpeak_end": None}, "both of its times"),
        ({"offpeak_start": "25:00"}, "like 23:00"),
        ({"offpeak_start": "06:00"}, "same time"),
    ],
)
def test_a_period_is_checked(change: dict[str, Any], message: str) -> None:
    with pytest.raises(SettingsError, match=message):
        check_period({**TWO_RATE, **change})


async def test_other_options(page: Page) -> None:
    old = (await page.account())["properties"][1]
    reply = await page.change(
        "options", changes={"recheck_days": 90, "ignored_properties": [old["id"]]}
    )
    assert reply["result"] == {"saved": True}
    account = await page.account()
    assert account["recheck_days"] == 90
    assert [p["ignored"] for p in account["properties"]] == [False, True]

    reply = await page.change("options", changes={"ignored_properties": ["someone-elses"]})
    assert "isn't on this Bright account" in reply["error"]["message"]
    reply = await page.change("options", changes={"recheck_days": 7})
    assert not reply["success"]


async def test_the_page_stays_put_while_a_change_is_saved(page: Page, hass: HomeAssistant) -> None:
    # Home Assistant moves people off a page that goes away, even for a moment.
    with patch.object(frontend, "async_remove_panel") as remove:
        await page.change("options", changes={"recheck_days": 90})
        remove.assert_not_called()
    # Unless hiding it was the change.
    await page.change("options", changes={"show_panel": False})
    assert not frontend.async_panel_exists(hass, PANEL_URL_PATH)
    await page.change("options", changes={"show_panel": True})
    assert frontend.async_panel_exists(hass, PANEL_URL_PATH)


async def test_the_page_goes_when_the_account_is_deleted(page: Page, hass: HomeAssistant) -> None:
    await hass.config_entries.async_remove(page.entry.entry_id)
    assert not frontend.async_panel_exists(hass, PANEL_URL_PATH)
    assert (await page.send("settings"))["result"]["accounts"] == []
    reply = await page.change("options", changes={"recheck_days": 90})
    assert "isn't set up any more" in reply["error"]["message"]


async def test_busy_until_the_reload_has_finished(page: Page) -> None:
    importer = page.entry.runtime_data.importer
    async with importer._lock:  # an import is running, so the change has to wait
        await page.send(
            "settings/options", entry_id=page.entry.entry_id, changes={"recheck_days": 90}
        )
        assert (await page.account())["busy"]
        reply = await page.send(
            "settings/options", entry_id=page.entry.entry_id, changes={"recheck_days": 0}
        )
        assert "still being saved" in reply["error"]["message"]
    await page.hass.async_block_till_done(wait_background_tasks=True)
    assert not (await page.account())["busy"]
    assert page.entry.options["recheck_days"] == 90


async def test_new_password_is_checked_and_saved(
    page: Page, hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    page.entry.async_start_reauth(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.config_entries.flow.async_progress()

    reply = await page.change("login", username=" new@example.com ", password="new-password")
    assert reply["result"] == {"saved": True}
    assert page.entry.data[CONF_USERNAME] == page.entry.title == "new@example.com"
    assert page.entry.data[CONF_PASSWORD] == "new-password"
    assert page.entry.state is ConfigEntryState.LOADED
    assert hass.config_entries.flow.async_progress() == []
    assert frontend.async_panel_exists(hass, PANEL_URL_PATH)


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        ({"json": login_ok("00000000-0000-4000-8000-0000000000ff")}, "different Bright account"),
        ({"json": {"valid": False}, "status": 401}, "didn't accept"),
        ({"status": 503}, "Nothing was changed"),
    ],
)
async def test_a_login_that_does_not_work_changes_nothing(
    page: Page, aioclient_mock: AiohttpClientMocker, answer: dict[str, Any], message: str
) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{BASE}/auth", **answer)
    mock_account(aioclient_mock)
    reply = await page.change("login", username="user@example.com", password="other")
    assert message in reply["error"]["message"]
    assert page.entry.data[CONF_PASSWORD] == "not-a-real-password"
    reply = await page.change("login", username="user@example.com", password="")
    assert "both" in reply["error"]["message"]


async def test_when_glowmarkt_cannot_be_reached(page: Page, hass: HomeAssistant) -> None:
    await hass.config_entries.async_unload(page.entry.entry_id)
    account = await page.account()
    assert not account["loaded"]
    reply = await page.change("options", changes={"recheck_days": 90})
    assert "can't be reached" in reply["error"]["message"]
    reply = await page.change("energy")
    assert "can't be reached" in reply["error"]["message"]


async def test_add_to_the_energy_dashboard(page: Page, hass: HomeAssistant) -> None:
    assert (await page.send("settings"))["result"]["energy"] == "none"
    reply = await page.change("energy")
    assert reply["result"] == {"outcome": "added"}
    assert (await page.send("settings"))["result"]["energy"] == "ours"

    manager = await async_get_manager(hass)
    assert manager.data is not None
    for source in manager.data["energy_sources"]:
        source["stat_energy_from"] = "sensor.something_else"
    assert (await page.send("settings"))["result"]["energy"] == "other"
