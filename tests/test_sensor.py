"""Sensors and the Repairs warnings that go with them."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.uk_smart_meter_statistics.const import DOMAIN

from .conftest import load_fixture
from .helpers import ACCOUNT_ID, FIRST_TIME, mock_account
from .test_statistics import DAY, TARIFF, _half_hours, _mock_glow

NOW = datetime(2026, 11, 4, 10, 10, tzinfo=UTC)
# 3 Nov in full plus 4 Nov up to 10:00, 1 kWh per half hour at 7.5p.
HALVES = 48 + 20
ELEC = "sensor.smart_meter_dcc_sourced_electricity_import"


async def _setup(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    options: dict | None = None,
) -> MockConfigEntry:
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to(NOW)
    _mock_glow(
        aioclient_mock,
        _half_hours(DAY, [1.0] * HALVES),
        _half_hours(DAY, [7.5] * HALVES),
        first=DAY,
        tariff_list=load_fixture("tariff_list_elec_cost.json"),
    )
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


def _value(hass: HomeAssistant, entity_id: str) -> float:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return float(state.state)


def _issue_ids(hass: HomeAssistant) -> list[str]:
    return [issue_id for (domain, issue_id) in ir.async_get(hass).issues if domain == DOMAIN]


async def test_today_rolls_over_at_midnight_before_the_next_import(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, aioclient_mock, freezer)
    assert _value(hass, f"{ELEC}_today") == pytest.approx(20)

    freezer.move_to(datetime(2026, 11, 5, 0, 0, 1, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    # 4 Nov is now yesterday. Data was arriving, so nothing yet today is 0.
    assert _value(hass, f"{ELEC}_yesterday") == pytest.approx(20)
    assert _value(hass, f"{ELEC}_today") == 0
    # Only 4 Nov up to 10:00 is in, so yesterday is a part day.
    assert hass.states.get(f"{ELEC}_yesterday").attributes["complete"] is False
    assert hass.states.get(f"{ELEC}_cost_yesterday").attributes["complete"] is False


async def test_sensors_with_glowmarkt_tariff(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, aioclient_mock, freezer)

    assert _value(hass, f"{ELEC}_yesterday") == pytest.approx(48)
    assert _value(hass, f"{ELEC}_today") == pytest.approx(20)
    # Glowmarkt's unit cost plus its standing charge (52.5p since 20 Oct).
    assert _value(hass, f"{ELEC}_cost_yesterday") == pytest.approx(48 * 0.075 + 0.525)
    assert _value(hass, f"{ELEC}_cost_today") == pytest.approx(20 * 0.075 + 0.525)
    # Every hour of 3 Nov is in; 4 Nov is still filling in.
    assert hass.states.get(f"{ELEC}_yesterday").attributes["complete"] is True
    assert hass.states.get(f"{ELEC}_cost_yesterday").attributes["complete"] is True
    assert hass.states.get(f"{ELEC}_today").attributes["complete"] is False
    assert _value(hass, f"{ELEC}_unit_rate") == pytest.approx(0.075)
    # Nothing is missing in the 24 hours up to the newest reading.
    latest = hass.states.get(f"{ELEC}_latest_data")
    assert latest.attributes["missing_half_hours"] == 0
    assert latest.attributes["first_missing"] is None
    assert _value(hass, f"{ELEC}_standing_charge") == pytest.approx(0.525)
    assert hass.states.get(f"{ELEC}_unit_rate").attributes["unit_of_measurement"] == "GBP/kWh"
    assert hass.states.get(f"{ELEC}_latest_data").state == "2026-11-04T10:00:00+00:00"
    # The newest half hour, with the last 24 hours of half hours for charts.
    last = hass.states.get(f"{ELEC}_last_half_hour")
    assert float(last.state) == pytest.approx(1.0)
    readings = last.attributes["readings"]
    assert len(readings) == 48
    assert readings[0] == {"start": "2026-11-03T10:00:00+00:00", "kwh": 1.0}
    assert readings[-1]["start"] == "2026-11-04T09:30:00+00:00"
    no_new = hass.states.get("binary_sensor.smart_meter_dcc_sourced_electricity_import_no_new_data")
    assert no_new.state == "off"

    # Gas has never sent data: its sensors are unknown, not 0.
    assert hass.states.get("sensor.smart_meter_dcc_sourced_gas_today").state == "unknown"
    gas_flag = hass.states.get("binary_sensor.smart_meter_dcc_sourced_gas_no_new_data")
    assert gas_flag.state == "unknown"
    assert _issue_ids(hass) == []


async def test_unit_rate_follows_your_offpeak_window(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, aioclient_mock, freezer, TARIFF)
    assert _value(hass, f"{ELEC}_unit_rate") == pytest.approx(0.30)
    assert _value(hass, f"{ELEC}_standing_charge") == pytest.approx(0.50)

    # 23:00 on the clock in GMT: the off-peak rate, without waiting for a poll.
    later = datetime(2026, 11, 4, 23, 0, 1, tzinfo=UTC)
    freezer.move_to(later)
    async_fire_time_changed(hass, later)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _value(hass, f"{ELEC}_unit_rate") == pytest.approx(0.075)


async def test_consent_ending_soon_warns(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    consents = copy.deepcopy(load_fixture("verification_status.json"))
    ends = NOW + timedelta(days=10)
    consents["meterPointVerification"][2]["isValidUntil"] = ends.isoformat()
    # An expired, unverified consent from an old address is not warned about.
    one_property = load_fixture("virtualentity.json")[:1]
    mock_account(aioclient_mock, entities=one_property, consents=consents)
    entry = await _setup(hass, aioclient_mock, freezer)

    issue_id = f"consent_expiring_{entry.entry_id}"
    assert _issue_ids(hass) == [issue_id]
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_placeholders == {"day": "14 Nov 2026", "count": "1"}

    # Deleting the integration clears its warnings.
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert _issue_ids(hass) == []


async def test_refused_data_warns_and_sensors_go_unavailable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to(NOW)
    mock_account(aioclient_mock, entities=load_fixture("virtualentity.json")[:1])
    aioclient_mock.get(FIRST_TIME, status=401)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT_ID,
        data={CONF_USERNAME: "user@example.com", CONF_PASSWORD: "not-a-real-password"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert [i for i in _issue_ids(hass) if i.startswith("data_refused_")]
    assert hass.states.get(f"{ELEC}_today").state == "unavailable"
