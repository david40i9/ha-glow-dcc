"""Tests for setting up UK Smart Meter Statistics from the UI."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.uk_smart_meter_statistics.const import DOMAIN

from .helpers import ACCOUNT_ID, BASE, login_ok, mock_account


@pytest.fixture(autouse=True)
def no_setup() -> Iterator[None]:
    """Don't actually set up the entry (that needs the recorder)."""
    with patch("custom_components.uk_smart_meter_statistics.async_setup_entry", return_value=True):
        yield


USER_INPUT = {CONF_USERNAME: " user@example.com ", CONF_PASSWORD: "not-a-real-password"}


async def _start(hass: HomeAssistant) -> str:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return str(result["flow_id"])


async def test_user_flow_creates_entry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    flow_id = await _start(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "choices"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"add_to_energy": False}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "user@example.com"
    assert result["data"] == {
        CONF_USERNAME: "user@example.com",
        CONF_PASSWORD: "not-a-real-password",
        "show_welcome": True,
        "add_to_energy": False,
    }
    # New installs check older gaps, and get the sidebar page unless they say no.
    assert result["options"] == {"recheck_days": 30, "show_panel": True}
    assert result["result"].unique_id == ACCOUNT_ID


async def test_user_flow_can_leave_out_the_sidebar_page(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock)
    flow_id = await _start(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["step_id"] == "choices"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"add_to_energy": False, "show_panel": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"]["show_panel"] is False


async def test_bad_password_shows_error_and_can_retry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock, login_status=401, login={"valid": False})
    flow_id = await _start(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    mock_account(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["step_id"] == "choices"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"add_to_energy": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_cannot_connect(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{BASE}/auth", exc=TimeoutError())
    flow_id = await _start(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["errors"] == {"base": "cannot_connect"}


async def test_account_without_meters(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_account(aioclient_mock, entities=[])
    flow_id = await _start(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["errors"] == {"base": "no_meters"}


async def test_same_account_twice_is_refused(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=ACCOUNT_ID, data={}).add_to_hass(hass)
    mock_account(aioclient_mock)
    flow_id = await _start(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT_ID,
        title="user@example.com",
        data={CONF_USERNAME: "user@example.com", CONF_PASSWORD: "old-password"},
    )
    entry.add_to_hass(hass)
    return entry


async def test_reauth_updates_password(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    mock_account(aioclient_mock)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-password"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_PASSWORD] == "new-password"


async def test_reauth_reloads_without_a_deprecation_warning(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, caplog: pytest.LogCaptureFixture
) -> None:
    entry = _entry(hass)
    entry.add_update_listener(AsyncMock())  # like the integration's own listener
    mock_account(aioclient_mock)
    result = await entry.start_reauth_flow(hass)
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "new-password"}
        )
    reload.assert_called_once_with(entry.entry_id)
    assert "update listener" not in caplog.text


async def test_reauth_wrong_password(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    mock_account(aioclient_mock, login_status=401, login={"valid": False})
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "still-wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data[CONF_PASSWORD] == "old-password"


async def test_reauth_different_account_refused(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    mock_account(aioclient_mock, login=login_ok("00000000-0000-4000-8000-0000000000ff"))
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-password"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert entry.data[CONF_PASSWORD] == "old-password"


# ------------------------------------------------------------ options flow


def _loaded_entry(hass: HomeAssistant, options: dict[str, Any] | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT_ID,
        data={CONF_USERNAME: "user@example.com", CONF_PASSWORD: "pw"},
        options=options or {},
        state=ConfigEntryState.LOADED,
    )
    entry.add_to_hass(hass)
    return entry


async def test_options_wait_until_the_account_is_running(hass: HomeAssistant) -> None:
    """A tariff saved while setup is retrying would never price the past again."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT_ID,
        data={CONF_USERNAME: "user@example.com", CONF_PASSWORD: "pw"},
        state=ConfigEntryState.SETUP_RETRY,
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_loaded"


async def _open(hass: HomeAssistant, entry: MockConfigEntry, step: str) -> str:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )
    assert result["step_id"] == step
    return str(result["flow_id"])


TWO_RATE_INPUT = {
    "meter": "electricity_import",
    "start": "2026-10-20",
    "standing_charge": 52.0,
    "unit_rate": 32.0,
    "offpeak_rate": 7.5,
    "offpeak_start": "23:00:00",
    "offpeak_end": "06:00:00",
}


async def test_add_two_rate_tariff(hass: HomeAssistant) -> None:
    entry = _loaded_entry(hass)
    flow_id = await _open(hass, entry, "add_tariff")
    result = await hass.config_entries.options.async_configure(flow_id, TWO_RATE_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["tariffs"] == {
        "electricity_import": [
            {
                "start": "2026-10-20",
                "standing_charge": 52.0,
                "unit_rate": 32.0,
                "offpeak_rate": 7.5,
                "offpeak_start": "23:00",
                "offpeak_end": "06:00",
            }
        ]
    }


async def test_add_flat_tariff_and_replace_same_start(hass: HomeAssistant) -> None:
    flat = {"meter": "gas", "start": "2026-11-01", "standing_charge": 30, "unit_rate": 7}
    entry = _loaded_entry(hass, {"tariffs": {"gas": [{**flat, "meter": None}]}})
    flow_id = await _open(hass, entry, "add_tariff")
    await hass.config_entries.options.async_configure(
        flow_id, {**flat, "standing_charge": 35.5, "unit_rate": 8.5}
    )
    assert entry.options["tariffs"]["gas"] == [
        {"start": "2026-11-01", "standing_charge": 35.5, "unit_rate": 8.5}
    ]


async def test_offpeak_fields_must_all_be_filled(hass: HomeAssistant) -> None:
    entry = _loaded_entry(hass)
    flow_id = await _open(hass, entry, "add_tariff")
    partial = {k: v for k, v in TWO_RATE_INPUT.items() if k != "offpeak_end"}
    result = await hass.config_entries.options.async_configure(flow_id, partial)
    assert result["errors"] == {"base": "offpeak_incomplete"}
    same = {**TWO_RATE_INPUT, "offpeak_end": "23:00:00"}
    result = await hass.config_entries.options.async_configure(flow_id, same)
    assert result["errors"] == {"base": "offpeak_empty"}


async def test_cost_source_needs_a_tariff(hass: HomeAssistant) -> None:
    entry = _loaded_entry(hass)
    flow_id = await _open(hass, entry, "cost_source")
    result = await hass.config_entries.options.async_configure(
        flow_id, {"electricity_import": "tariff", "gas": "glow"}
    )
    assert result["errors"] == {"electricity_import": "no_tariff"}


async def test_cost_source_and_remove_tariff(hass: HomeAssistant) -> None:
    period = {"start": "2026-10-20", "standing_charge": 52.0, "unit_rate": 32.0}
    entry = _loaded_entry(hass, {"tariffs": {"electricity_import": [period]}})
    flow_id = await _open(hass, entry, "cost_source")
    await hass.config_entries.options.async_configure(
        flow_id, {"electricity_import": "tariff", "gas": "glow"}
    )
    assert entry.options["cost_source"] == {"electricity_import": "tariff", "gas": "glow"}

    flow_id = await _open(hass, entry, "remove_tariff")
    await hass.config_entries.options.async_configure(
        flow_id, {"periods": ["electricity_import|2026-10-20"]}
    )
    assert entry.options["tariffs"] == {}
    # Without a tariff, that meter falls back to Glowmarkt's cost.
    assert entry.options["cost_source"] == {"gas": "glow"}


async def test_a_change_to_past_days_asks_what_to_do(hass: HomeAssistant) -> None:
    from unittest.mock import MagicMock

    entry = _loaded_entry(hass)
    importer = MagicMock()
    importer.would_reprice.return_value = True
    entry.runtime_data = MagicMock(importer=importer)

    flow_id = await _open(hass, entry, "add_tariff")
    result = await hass.config_entries.options.async_configure(flow_id, TWO_RATE_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reprice"
    assert "tariffs" not in entry.options  # nothing saved until you choose

    result = await hass.config_entries.options.async_configure(flow_id, {"mode": "keep"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert importer.reprice_mode == "keep"
    assert "electricity_import" in entry.options["tariffs"]


async def test_recheck_gaps_choice_is_saved(hass: HomeAssistant) -> None:
    entry = _loaded_entry(hass)
    flow_id = await _open(hass, entry, "recheck_gaps")
    result = await hass.config_entries.options.async_configure(flow_id, {"recheck_days": "90"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["recheck_days"] == 90


async def test_options_menu_offers_the_energy_dashboard_step(hass: HomeAssistant) -> None:
    from unittest.mock import MagicMock, patch

    entry = _loaded_entry(hass)
    entry.runtime_data = MagicMock(virtual_entities=[object()], all_virtual_entities=[])
    flow_id = await _open(hass, entry, "add_to_energy")
    with patch(
        "custom_components.uk_smart_meter_statistics.config_flow.async_add_to_energy_dashboard",
        return_value="already_set_up",
    ):
        result = await hass.config_entries.options.async_configure(flow_id, {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "energy_already_set_up"


async def test_sidebar_page_can_be_turned_off(hass: HomeAssistant) -> None:
    entry = _loaded_entry(hass)
    flow_id = await _open(hass, entry, "sidebar_page")
    result = await hass.config_entries.options.async_configure(flow_id, {"show_panel": False})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["show_panel"] is False
