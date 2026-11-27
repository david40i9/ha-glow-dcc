"""Setting up, retrying and unloading the integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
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
