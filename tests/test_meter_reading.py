"""Estimated meter reading: a reading you enter plus the usage since."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.uk_smart_meter_statistics.const import DOMAIN
from custom_components.uk_smart_meter_statistics.meter_reading import MeterReading, estimate

from .conftest import load_fixture
from .test_sensor import ELEC, HALVES, NOW, _setup
from .test_statistics import DAY, _half_hours, _mock_glow

READING = f"{ELEC}_meter_reading_estimated"


async def _set(hass: HomeAssistant, entity_id: str = READING, **data: Any) -> None:
    await hass.services.async_call(
        DOMAIN, "set_meter_reading", {"entity_id": entity_id, **data}, blocking=True
    )
    await hass.async_block_till_done()


def test_matched_to_nearest_hour() -> None:
    at = datetime(2026, 11, 3, 12, 29, tzinfo=UTC)
    assert MeterReading(1.0, at).hour == datetime(2026, 11, 3, 12, tzinfo=UTC)
    assert MeterReading(1.0, at + timedelta(minutes=1)).hour == datetime(
        2026, 11, 3, 13, tzinfo=UTC
    )
    assert estimate(MeterReading(100.0, at), 50.0, 60.0) == 100.0  # never goes backwards


async def test_meter_reading_adds_usage_since(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    entry = await _setup(hass, aioclient_mock, freezer)
    await async_wait_recording_done(hass)
    assert hass.states.get(READING).state == "unknown"

    # Read at 12:00 on 3 Nov; 22 hours at 2 kWh have been reported since.
    await _set(hass, reading=1000, taken_at="2026-11-03T12:00:00+00:00")
    state = hass.states.get(READING)
    assert float(state.state) == pytest.approx(1044)
    assert state.attributes["reading_entered"] == 1000
    assert state.attributes["estimated"] is True
    saved = hass_storage[f"{DOMAIN}.{entry.entry_id}.meter_readings"]["data"]
    assert list(saved.values()) == [{"reading": 1000.0, "taken_at": "2026-11-03T12:00:00+00:00"}]

    # An hour later, the next hour arrives and the reading moves on.
    later = NOW + timedelta(hours=1)
    freezer.move_to(later)
    aioclient_mock.clear_requests()
    _mock_glow(
        aioclient_mock,
        _half_hours(DAY, [1.0] * (HALVES + 2)),
        _half_hours(DAY, [7.5] * (HALVES + 2)),
        first=DAY,
        tariff_list=load_fixture("tariff_list_elec_cost.json"),
    )
    await entry.runtime_data.importer.async_update()
    await hass.async_block_till_done()
    assert float(hass.states.get(READING).state) == pytest.approx(1046)

    # After a restart the reading is loaded from storage.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(hass.states.get(READING).state) == pytest.approx(1046)


async def test_reading_now_waits_for_late_data(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, aioclient_mock, freezer)
    await async_wait_recording_done(hass)
    # Data so far ends at 10:00; read now (10:10): nothing has been used since yet.
    await _set(hass, reading=500.5)
    assert float(hass.states.get(READING).state) == pytest.approx(500.5)


async def test_reading_checks(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, aioclient_mock, freezer)
    with pytest.raises(ServiceValidationError):
        await _set(hass, reading=1, taken_at="2026-11-05T10:00:00+00:00")  # future
    with pytest.raises(ServiceValidationError):
        await _set(hass, entity_id=f"{ELEC}_today", reading=1)  # wrong sensor
    # A time without a zone is Home Assistant's local time.
    await _set(hass, reading=1, taken_at="2026-11-04 09:00:00")
    assert hass.states.get(READING).attributes["reading_taken_at"] == "2026-11-04T09:00:00+00:00"
    # Gas meters read in cubic metres, so gas has no estimated reading.
    assert hass.states.get("sensor.smart_meter_dcc_sourced_gas_meter_reading_estimated") is None
