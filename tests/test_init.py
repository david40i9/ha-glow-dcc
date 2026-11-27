"""Setting up, retrying and unloading the integration."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.loader import async_get_integration
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.uk_smart_meter_statistics.const import DOMAIN

from .helpers import ACCOUNT_ID, BASE, mock_account, no_data


async def test_integration_is_found(hass: HomeAssistant) -> None:
    """Home Assistant finds the integration and reads its manifest."""
    integration = await async_get_integration(hass, DOMAIN)
    assert integration.domain == "uk_smart_meter_statistics"
    # Must never clash with the integration it is meant to run beside.
    assert integration.domain != "hildebrandglow_dcc"
    assert integration.config_flow is True


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT_ID,
        title="user@example.com",
        data={CONF_USERNAME: "user@example.com", CONF_PASSWORD: "not-a-real-password"},
    )
    entry.add_to_hass(hass)
    return entry


async def test_setup_creates_a_device_per_property(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED

    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert sorted(d.name for d in devices if d.name) == [
        "Smart meter - DCC Sourced",
        "Smart meter - DCC Sourced (old)",
    ]

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_bad_password_starts_reauth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    mock_account(aioclient_mock, login_status=401, login={"valid": False})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_glowmarkt_down_retries_later(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    aioclient_mock.post(f"{BASE}/auth", status=503)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_diagnostics_hide_login(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    entry = _entry(hass)
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    text = str(diag)
    assert "not-a-real-password" not in text
    assert "user@example.com" not in text
    assert diag["entry"]["data"] == {CONF_USERNAME: "**REDACTED**", CONF_PASSWORD: "**REDACTED**"}
    assert {r["classifier"] for p in diag["properties"] for r in p["resources"]} >= {
        "electricity.consumption",
        "gas.consumption",
    }


OLD_PROPERTY = "00000000-0000-4000-8000-0000000000da"


async def test_an_ignored_property_gets_no_device(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    hass.config_entries.async_update_entry(entry, options={"ignored_properties": [OLD_PROPERTY]})
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert [d.name for d in devices] == ["Smart meter - DCC Sourced"]
    # It is still offered in the options, so it can be brought back.
    assert len(entry.runtime_data.all_virtual_entities) == 2
    assert len(entry.runtime_data.virtual_entities) == 1


async def test_ignoring_a_property_removes_it_and_unignoring_restores_it(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    registry = dr.async_get(hass)
    assert len(dr.async_entries_for_config_entry(registry, entry.entry_id)) == 2

    async def choose(ignored: list[str]) -> None:
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert "ignore_properties" in result["menu_options"]
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "ignore_properties"}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"ignored_properties": ignored}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done(wait_background_tasks=True)

    await choose([OLD_PROPERTY])
    assert entry.options["ignored_properties"] == [OLD_PROPERTY]
    assert [d.name for d in dr.async_entries_for_config_entry(registry, entry.entry_id)] == [
        "Smart meter - DCC Sourced"
    ]

    await choose([])
    assert len(dr.async_entries_for_config_entry(registry, entry.entry_id)) == 2


async def test_a_new_install_shows_the_next_steps_once(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    hass.config_entries.async_update_entry(entry, data={**entry.data, "show_welcome": True})
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    with patch(
        "custom_components.uk_smart_meter_statistics.persistent_notification.async_create"
    ) as create:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert create.call_count == 1
        assert "Energy dashboard" in create.call_args.args[1]
        assert "show_welcome" not in entry.data

        # A reload (or restart) must not show it again.
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert create.call_count == 1


async def test_an_existing_install_gets_no_welcome_note(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    with patch(
        "custom_components.uk_smart_meter_statistics.persistent_notification.async_create"
    ) as create:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        create.assert_not_called()


async def test_energy_dashboard_step_runs_once_after_the_first_import(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    hass.config_entries.async_update_entry(entry, data={**entry.data, "add_to_energy": True})
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    with (
        patch(
            "custom_components.uk_smart_meter_statistics.async_add_to_energy_dashboard",
            return_value="added",
        ) as add,
        patch(
            "custom_components.uk_smart_meter_statistics.persistent_notification.async_create"
        ) as create,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert add.call_count == 1
        assert "Energy dashboard" in create.call_args.kwargs["title"]
        assert "add_to_energy" not in entry.data

        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert add.call_count == 1


async def test_diagnostics_hide_ignored_property_ids(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    entry = _entry(hass)
    hass.config_entries.async_update_entry(entry, options={"ignored_properties": [OLD_PROPERTY]})
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert OLD_PROPERTY not in str(diag)
    assert diag["options"]["ignored_properties"] == "**REDACTED**"


async def test_recheck_action_says_so_when_the_option_is_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    mock_account(aioclient_mock)
    no_data(aioclient_mock)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "recheck_gaps", {}, blocking=True)
