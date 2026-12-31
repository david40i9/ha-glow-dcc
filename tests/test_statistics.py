"""Tests for the statistics import: hourly buckets, running totals, late data."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    statistics_during_period,
    valid_statistic_id,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.uk_smart_meter_statistics.api import (
    GlowmarktClient,
    GlowmarktConnectionError,
    Reading,
    VirtualEntity,
)
from custom_components.uk_smart_meter_statistics.const import DOMAIN
from custom_components.uk_smart_meter_statistics.statistics import (
    PAIRINGS,
    MeterSummary,
    StatisticsImporter,
    build_rows,
    complete_hours,
    floor_half_hour,
    last_day_of_half_hours,
    statistic_id,
)

from .conftest import load_fixture
from .helpers import ACCOUNT_ID, BASE, FIRST_TIME, mock_account

ELEC = "00000000-0000-4000-8000-000000000004"
ELEC_COST = "00000000-0000-4000-8000-000000000002"
GAS = "00000000-0000-4000-8000-000000000008"
GAS_COST = "00000000-0000-4000-8000-000000000006"
VE = "00000000-0000-4000-8000-0000000000d9"  # the first property in virtualentity.json
STATISTICS = "custom_components.uk_smart_meter_statistics.statistics"
ELEC_SID = statistic_id(PAIRINGS[0].usage, ELEC)
COST_SID = statistic_id(PAIRINGS[0].cost, ELEC_COST)  # type: ignore[arg-type]
# The cost statistic of a meter Glowmarkt has no cost for, priced from your tariff.
TARIFF_COST_SID = statistic_id(PAIRINGS[0].cost, ELEC)  # type: ignore[arg-type]
NOW = datetime(2026, 11, 5, 10, 20, tzinfo=UTC)
START = datetime(2026, 11, 3, 10, tzinfo=UTC)


def _readings(name: str) -> list[Reading]:
    return [
        Reading(datetime.fromtimestamp(ts, UTC), None if v is None else float(v))
        for ts, v in load_fixture(name)["data"]
    ]


# ------------------------------------------------------------- pure helpers


def test_statistic_ids_are_valid() -> None:
    assert (
        ELEC_SID
        == "uk_smart_meter_statistics:electricity_import_00000000_0000_4000_8000_000000000004"
    )
    for pairing in PAIRINGS:
        assert valid_statistic_id(statistic_id(pairing.usage, ELEC))
        if pairing.cost:
            assert valid_statistic_id(statistic_id(pairing.cost, ELEC))


def test_floor_half_hour() -> None:
    assert floor_half_hour(datetime(2026, 1, 1, 9, 59, 59, tzinfo=UTC)) == datetime(
        2026, 1, 1, 9, 30, tzinfo=UTC
    )
    assert floor_half_hour(datetime(2026, 1, 1, 9, 7, tzinfo=UTC)) == datetime(
        2026, 1, 1, 9, 0, tzinfo=UTC
    )


def test_complete_hours_skip_late_half_hours() -> None:
    readings = _readings("readings_elec_pt30m.json")
    hours = complete_hours(readings)
    # Every hour kept has both halves; any hour with a null half is left out.
    by_start = {r.start: r.value for r in readings}
    for hour, value in hours.items():
        first, second = by_start[hour], by_start[hour + timedelta(minutes=30)]
        assert first is not None
        assert second is not None
        assert value == pytest.approx(first + second)
    missing = {r.start.replace(minute=0) for r in readings if r.value is None}
    assert missing
    assert not missing & set(hours)
    # The night-time charging run is there.
    assert hours[datetime(2026, 11, 3, 23, tzinfo=UTC)] == pytest.approx(5.312 + 3.391)


def test_complete_hours_across_clock_change() -> None:
    """25 Oct 2026, 22:00 to 04:00 UTC: six full hours, the 04:00 half is held back."""
    hours = complete_hours(_readings("readings_elec_clock_change.json"))
    assert sorted(hours) == [
        datetime(2026, 10, 24, 22, tzinfo=UTC) + timedelta(hours=i) for i in range(6)
    ]


def test_last_day_of_half_hours_keeps_gaps() -> None:
    start = datetime(2026, 11, 5, 18, tzinfo=UTC)
    readings = [
        Reading(start, 1.0),
        Reading(start + timedelta(minutes=30), None),
        Reading(start + timedelta(hours=1), 2.0),
        Reading(start + timedelta(hours=2), None),  # newer, but empty
    ]
    day = last_day_of_half_hours(readings)
    assert len(day) == 48
    assert day[-1] == Reading(start + timedelta(hours=1), 2.0)
    assert day[-2] == Reading(start + timedelta(minutes=30), None)
    assert day[0].start == start + timedelta(hours=1) - timedelta(minutes=30 * 47)
    assert last_day_of_half_hours([Reading(start, None)]) == []


def test_missing_half_hours_lists_the_gaps() -> None:
    start = datetime(2026, 11, 4, 0, 0, tzinfo=UTC)
    readings = [Reading(start + timedelta(minutes=30 * i), 1.0) for i in range(48)]
    readings[5] = Reading(readings[5].start, None)
    readings[9] = Reading(readings[9].start, None)
    summary = MeterSummary(half_hours=last_day_of_half_hours(readings))
    assert summary.missing_half_hours == [readings[5].start, readings[9].start]


def test_build_rows_running_total() -> None:
    hours = {
        datetime(2026, 1, 1, 1, tzinfo=UTC): 2.0,
        datetime(2026, 1, 1, 0, tzinfo=UTC): 1.0,
        datetime(2026, 1, 1, 3, tzinfo=UTC): 4.0,
    }
    rows = build_rows(hours, base_sum=10.0)
    assert [r["sum"] for r in rows] == [11.0, 13.0, 17.0]
    assert [r["state"] for r in rows] == [1.0, 2.0, 4.0]


# ------------------------------------------------------- end-to-end import


def _mock_glow(
    mocked: AiohttpClientMocker,
    elec: Any,
    cost: Any,
    first: datetime = START,
    tariff_list: Any = None,
    *,
    glow_cost: bool = True,
) -> None:
    one_property = load_fixture("virtualentity.json")[:1]
    resources = load_fixture("virtualentity_resources.json")
    if not glow_cost:  # Glowmarkt has no electricity cost for this meter
        resources = {
            **resources,
            "resources": [r for r in resources["resources"] if r["resourceId"] != ELEC_COST],
        }
    mock_account(mocked, entities=one_property, resources=resources)
    mocked.get(
        f"{BASE}/resource/{ELEC}/first-time", json={"data": {"firstTs": int(first.timestamp())}}
    )
    mocked.get(FIRST_TIME, json={"data": {}})  # gas: no data
    for resource, body in ((ELEC, elec), (ELEC_COST, cost)):
        if callable(body):
            mocked.get(re.compile(rf"/resource/{resource}/readings"), side_effect=body)
        else:
            mocked.get(re.compile(rf"/resource/{resource}/readings"), json=body)
    mocked.get(f"{BASE}/resource/{ELEC_COST}/tariff", json=load_fixture("tariff_elec_cost.json"))
    mocked.get(
        f"{BASE}/resource/{ELEC_COST}/tariff-list",
        json=tariff_list if tariff_list is not None else {"data": []},
    )


async def _setup(hass: HomeAssistant, options: dict[str, Any] | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT_ID,
        data={CONF_USERNAME: "user@example.com", CONF_PASSWORD: "not-a-real-password"},
        options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    # The first import runs as a background task.
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    return entry


async def _stats(hass: HomeAssistant, sid: str) -> list[dict[str, Any]]:
    result = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2026, 1, 1, tzinfo=UTC),
        None,
        {sid},
        "hour",
        None,
        {"state", "sum"},
    )
    return [dict(row) for row in result.get(sid, [])]


async def test_first_import_backfills_hourly_usage_and_cost(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    elec = load_fixture("readings_elec_pt30m.json")
    cost = load_fixture("readings_elec_cost_pt30m.json")
    _mock_glow(aioclient_mock, elec, cost)
    await _setup(hass)

    usage_rows = await _stats(hass, ELEC_SID)
    expected = complete_hours(_readings("readings_elec_pt30m.json"))
    assert len(usage_rows) == len(expected)
    assert usage_rows[-1]["sum"] == pytest.approx(sum(expected.values()))
    assert usage_rows[0]["start"] == START.timestamp()

    cost_rows = await _stats(hass, COST_SID)
    # Cost is only written for hours whose usage has arrived (cost reports 0 otherwise).
    assert [r["start"] for r in cost_rows] == [r["start"] for r in usage_rows]
    expected_cost = complete_hours(_readings("readings_elec_cost_pt30m.json"), scale=0.01)
    assert cost_rows[-1]["sum"] == pytest.approx(sum(expected_cost[h] for h in expected))
    # Pounds, not pence: a few pounds over two days, not hundreds.
    assert 0 < cost_rows[-1]["sum"] < 20


def _half_hours(start: datetime, values: list[float | None]) -> dict[str, Any]:
    return {
        "data": [
            [int((start + timedelta(minutes=30 * i)).timestamp()), v] for i, v in enumerate(values)
        ]
    }


async def test_late_hour_fills_in_and_totals_are_corrected(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    """Data for 11:00 arrives a poll later than 12:00: the totals after it are fixed."""
    freezer.move_to(datetime(2026, 11, 3, 13, 10, tzinfo=UTC))
    first = datetime(2026, 11, 3, 10, tzinfo=UTC)
    gap = _half_hours(first, [1, 1, None, None, 3, 3])
    _mock_glow(aioclient_mock, gap, _half_hours(first, [10] * 6), first=first)
    entry = await _setup(hass)

    rows = await _stats(hass, ELEC_SID)
    assert [(r["state"], r["sum"]) for r in rows] == [(2, 2), (6, 8)]

    aioclient_mock.clear_requests()
    filled = _half_hours(first, [1, 1, 2, 2, 3, 3])
    _mock_glow(aioclient_mock, filled, _half_hours(first, [10] * 6), first=first)
    await entry.runtime_data.importer.async_update()
    await async_wait_recording_done(hass)

    rows = await _stats(hass, ELEC_SID)
    assert [(r["state"], r["sum"]) for r in rows] == [(2, 2), (4, 6), (6, 12)]
    cost = await _stats(hass, COST_SID)
    assert [r["sum"] for r in cost] == pytest.approx([0.2, 0.4, 0.6])


async def test_poll_with_nothing_new_writes_nothing(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    """The same readings again aren't sent to the database a second time."""
    freezer.move_to(datetime(2026, 11, 3, 13, 10, tzinfo=UTC))
    first = datetime(2026, 11, 3, 10, tzinfo=UTC)
    _mock_glow(
        aioclient_mock, _half_hours(first, [1] * 4), _half_hours(first, [10] * 4), first=first
    )
    entry = await _setup(hass)
    importer = entry.runtime_data.importer
    # The first ordinary poll re-reads from 3 days back, a different window
    # from the back-fill, so it writes once more.
    await importer.async_update()

    with patch(f"{STATISTICS}.async_add_external_statistics") as write:
        await importer.async_update()
        assert write.call_count == 0

        # A new hour arrives: both statistics are written again.
        aioclient_mock.clear_requests()
        _mock_glow(
            aioclient_mock, _half_hours(first, [1] * 6), _half_hours(first, [10] * 6), first=first
        )
        await importer.async_update()
        assert write.call_count == 2


async def test_one_meter_failing_does_not_stop_the_others(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(datetime(2026, 11, 3, 13, 10, tzinfo=UTC))
    first = datetime(2026, 11, 3, 10, tzinfo=UTC)
    one_property = load_fixture("virtualentity.json")[:1]
    mock_account(aioclient_mock, entities=one_property)
    # Electricity is down; gas answers.
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/first-time", status=503)
    aioclient_mock.get(
        f"{BASE}/resource/{GAS}/first-time", json={"data": {"firstTs": int(first.timestamp())}}
    )
    aioclient_mock.get(re.compile(rf"/resource/{GAS}/readings"), json=_half_hours(first, [2] * 4))
    aioclient_mock.get(
        re.compile(rf"/resource/{GAS_COST}/readings"), json=_half_hours(first, [5] * 4)
    )
    aioclient_mock.get(f"{BASE}/resource/{GAS_COST}/tariff", json={"data": []})
    aioclient_mock.get(f"{BASE}/resource/{GAS_COST}/tariff-list", json={"data": []})
    entry = await _setup(hass)

    gas = await _stats(hass, statistic_id(PAIRINGS[2].usage, GAS))
    assert [r["sum"] for r in gas] == [4, 8]
    assert await _stats(hass, ELEC_SID) == []
    # The pass still counts as failed, so the next poll tries electricity again.
    assert entry.runtime_data.importer.last_success is None


async def test_hour_arriving_five_days_late_is_still_filled_in(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(datetime(2026, 11, 8, 13, 10, tzinfo=UTC))
    first = datetime(2026, 11, 3, 10, tzinfo=UTC)
    gap = _half_hours(first, [1, 1, None, None, 3, 3])
    _mock_glow(aioclient_mock, gap, _half_hours(first, [10] * 6), first=first)
    entry = await _setup(hass)
    assert [r["sum"] for r in await _stats(hass, ELEC_SID)] == [2, 8]

    aioclient_mock.clear_requests()
    filled = _half_hours(first, [1, 1, 2, 2, 3, 3])
    _mock_glow(aioclient_mock, filled, _half_hours(first, [10] * 6), first=first)
    await entry.runtime_data.importer.async_update()
    await async_wait_recording_done(hass)
    assert [r["sum"] for r in await _stats(hass, ELEC_SID)] == [2, 6, 12]


async def test_refused_meter_is_tried_again_a_day_later(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(datetime(2026, 11, 3, 13, 10, tzinfo=UTC))
    one_property = load_fixture("virtualentity.json")[:1]
    mock_account(aioclient_mock, entities=one_property)
    aioclient_mock.get(FIRST_TIME, status=401)
    entry = await _setup(hass)
    importer = entry.runtime_data.importer
    assert ELEC in importer.refused

    # Consent is renewed in the Bright app. A day later the meter is read again.
    freezer.move_to(datetime(2026, 11, 4, 13, 40, tzinfo=UTC))
    aioclient_mock.clear_requests()
    first = datetime(2026, 11, 4, 10, tzinfo=UTC)
    _mock_glow(
        aioclient_mock, _half_hours(first, [1] * 4), _half_hours(first, [10] * 4), first=first
    )
    await importer.async_update()
    await async_wait_recording_done(hass)
    assert ELEC not in importer.refused
    assert [r["sum"] for r in await _stats(hass, ELEC_SID)] == [2, 4]
    assert not [i for i in _issue_ids(hass) if i.startswith("data_refused_")]


async def test_lapsed_consent_is_skipped_not_retried(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    one_property = load_fixture("virtualentity.json")[:1]
    mock_account(aioclient_mock, entities=one_property)
    aioclient_mock.get(FIRST_TIME, status=401)
    entry = await _setup(hass)

    importer = entry.runtime_data.importer
    assert ELEC in importer.refused
    calls_before = len(aioclient_mock.mock_calls)
    await importer.async_update()
    # Nothing is asked of the refused resources a second time.
    new_paths = [str(url) for _m, url, _d, _h in aioclient_mock.mock_calls[calls_before:]]
    assert not [p for p in new_paths if ELEC in p]


async def test_catch_up_asked_for_each_meter_on_the_half_hour(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    # The electricity meter says yes; the gas meter's request fails, which is ignored.
    # (Registered first, so these win over the helper's catch-all.)
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/catchup", json=load_fixture("catchup.json"))
    aioclient_mock.get(re.compile(r"/resource/[^/]+/catchup$"), status=500)
    _mock_glow(aioclient_mock, _half_hours(START, []), _half_hours(START, []))
    await _setup(hass)

    def catchups() -> list[str]:
        return [str(url) for _m, url, _d, _h in aioclient_mock.mock_calls if "catchup" in str(url)]

    assert catchups() == []
    freezer.move_to(datetime(2026, 11, 5, 10, 30, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    asked = catchups()
    assert any(ELEC in url for url in asked)
    # Only usage resources are asked, never the cost ones.
    assert not [url for url in asked if ELEC_COST in url]
    assert len(set(asked)) == 2  # electricity import and gas


async def test_glowmarkt_down_keeps_going(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    one_property = load_fixture("virtualentity.json")[:1]
    mock_account(aioclient_mock, entities=one_property)
    aioclient_mock.get(FIRST_TIME, status=503)
    entry = await _setup(hass)
    assert entry.runtime_data.importer.last_success is None
    assert await _stats(hass, ELEC_SID) == []


async def test_wrong_password_during_import_starts_reauth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    _mock_glow(aioclient_mock, {"data": []}, {"data": []})
    entry = await _setup(hass)

    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{BASE}/auth", status=401, json={"valid": False})
    aioclient_mock.get(re.compile(r"/resource/"), status=401)
    await entry.runtime_data.importer.async_update()
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_stale_meter_is_not_refetched_every_poll(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    """When the meter stops sending data, polls ask for the newest time only."""
    freezer.move_to(datetime(2026, 11, 3, 13, 10, tzinfo=UTC))
    first = datetime(2026, 11, 3, 10, tzinfo=UTC)
    _mock_glow(
        aioclient_mock, _half_hours(first, [1] * 6), _half_hours(first, [10] * 6), first=first
    )
    entry = await _setup(hass)

    freezer.move_to(datetime(2026, 11, 20, 13, 10, tzinfo=UTC))
    aioclient_mock.clear_requests()
    last_ts = int(datetime(2026, 11, 3, 12, 30, tzinfo=UTC).timestamp())
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/last-time", json={"data": {"lastTs": last_ts}})
    aioclient_mock.get(FIRST_TIME, json={"data": {}})  # gas: still no data
    aioclient_mock.get(
        f"{BASE}/user/verification/status", json=load_fixture("verification_status.json")
    )
    aioclient_mock.get(re.compile(r"/resource/[^/]+/catchup$"), json=load_fixture("catchup.json"))
    await entry.runtime_data.importer.async_update()
    paths = [url.path for _m, url, _d, _h in aioclient_mock.mock_calls]
    assert any(p.endswith("/last-time") for p in paths)
    assert not any(p.endswith("/readings") for p in paths)

    # Half of the next hour turning up isn't enough to write an hour, so
    # that doesn't start a re-fetch either.
    aioclient_mock.clear_requests()
    half = int(datetime(2026, 11, 3, 13, 0, tzinfo=UTC).timestamp())
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/last-time", json={"data": {"lastTs": half}})
    aioclient_mock.get(FIRST_TIME, json={"data": {}})
    await entry.runtime_data.importer.async_update()
    paths = [url.path for _m, url, _d, _h in aioclient_mock.mock_calls]
    assert not any(p.endswith("/readings") for p in paths)
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/last-time", json={"data": {"lastTs": last_ts}})
    aioclient_mock.get(FIRST_TIME, json={"data": {}})
    await entry.runtime_data.importer.async_update()

    # ...and it is reported: a Repairs warning and the "no new data" sensor.
    await hass.async_block_till_done()
    assert any(i.startswith("stale_") for i in _issue_ids(hass))
    no_new = hass.states.get("binary_sensor.smart_meter_dcc_sourced_electricity_import_no_new_data")
    assert no_new.state == "on"
    latest = hass.states.get("sensor.smart_meter_dcc_sourced_electricity_import_latest_data")
    assert latest.state == "2026-11-03T13:00:00+00:00"
    # Nothing has arrived for days, so "today" is unknown rather than 0.
    today = hass.states.get("sensor.smart_meter_dcc_sourced_electricity_import_today")
    assert today.state == "unknown"


async def test_repair_waits_four_days_but_the_sensor_does_not(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    """Glowmarkt can be days late: the sensor flags it after a day, Repairs after four."""
    freezer.move_to(datetime(2026, 11, 3, 13, 10, tzinfo=UTC))
    first = datetime(2026, 11, 3, 10, tzinfo=UTC)
    _mock_glow(
        aioclient_mock, _half_hours(first, [1] * 6), _half_hours(first, [10] * 6), first=first
    )
    entry = await _setup(hass)
    last_ts = int(datetime(2026, 11, 3, 12, 30, tzinfo=UTC).timestamp())

    # The setup mocks stay in place, so each poll re-reads the same six half hours.
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/last-time", json={"data": {"lastTs": last_ts}})
    aioclient_mock.get(
        f"{BASE}/user/verification/status", json=load_fixture("verification_status.json")
    )
    aioclient_mock.get(re.compile(r"/resource/[^/]+/catchup$"), json=load_fixture("catchup.json"))

    async def poll_at(when: datetime) -> None:
        freezer.move_to(when)
        await entry.runtime_data.importer.async_update()
        await hass.async_block_till_done()

    no_new_id = "binary_sensor.smart_meter_dcc_sourced_electricity_import_no_new_data"
    await poll_at(datetime(2026, 11, 5, 13, 10, tzinfo=UTC))  # two days quiet
    assert hass.states.get(no_new_id).state == "on"
    assert not any(i.startswith("stale_") for i in _issue_ids(hass))

    await poll_at(datetime(2026, 11, 7, 13, 10, tzinfo=UTC))  # four days and a bit
    assert any(i.startswith("stale_") for i in _issue_ids(hass))


# ---------------------------------------------------------- tariff and cost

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
DAY = datetime(2026, 11, 3, tzinfo=UTC)  # GMT, so local midnight is 00:00 UTC
# Your tariff for 48 x 1 kWh: 14 off-peak half hours at 7.5p, 34 peak at 30p.
TARIFF_DAY_GBP = (14 * 7.5 + 34 * 30.0) / 100
GLOW_DAY_GBP = 48 * 7.5 / 100  # Glowmarkt priced it all at 7.5p


async def _setup_with_options(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    options: dict[str, Any],
) -> MockConfigEntry:
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to(datetime(2026, 11, 4, 10, 10, tzinfo=UTC))
    _mock_glow(
        aioclient_mock, _half_hours(DAY, [1.0] * 48), _half_hours(DAY, [7.5] * 48), first=DAY
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT_ID,
        data={CONF_USERNAME: "user@example.com", CONF_PASSWORD: "not-a-real-password"},
        options=options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    return entry


def _issue_ids(hass: HomeAssistant) -> list[str]:
    from homeassistant.helpers import issue_registry as ir

    return [issue_id for (domain, issue_id) in ir.async_get(hass).issues if domain == DOMAIN]


async def test_glow_cost_plus_standing_charge_and_mismatch_warning(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup_with_options(hass, aioclient_mock, freezer, TARIFF)
    cost = await _stats(hass, COST_SID)
    assert cost[0]["start"] == DAY.timestamp()
    assert cost[0]["state"] == pytest.approx(2 * 0.075 + 0.50)  # standing charge at midnight
    assert cost[-1]["sum"] == pytest.approx(GLOW_DAY_GBP + 0.50)

    # Glowmarkt's £3.60 vs your tariff's £11.25 for the day: a Repairs warning.
    assert _issue_ids(hass) == [f"cost_mismatch_{entry.entry_id}_{VE}_electricity_import"]
    checks = entry.runtime_data.importer.cost_checks[(VE, "electricity_import")]
    assert [c.day.isoformat() for c in checks] == ["2026-11-03"]
    assert checks[0].tariff_gbp == pytest.approx(TARIFF_DAY_GBP)


async def test_a_second_property_that_agrees_keeps_the_first_ones_warning(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    """Each property has its own cost warning: one that agrees mustn't clear another's."""
    entry = await _setup_with_options(hass, aioclient_mock, freezer, TARIFF)
    importer = entry.runtime_data.importer
    other = VirtualEntity(ve_id="other-property", name="Old address")
    hours = {DAY + timedelta(hours=i): 1.0 for i in range(24)}  # one whole GMT day
    same = {hour: 0.1 for hour in hours}
    tz = dt_util.get_default_time_zone()
    importer._check_cost(other, PAIRINGS[0], same, same, hours, tz, "glow")

    assert _issue_ids(hass) == [f"cost_mismatch_{entry.entry_id}_{VE}_electricity_import"]
    assert set(importer.cost_checks) == {
        (VE, "electricity_import"),
        ("other-property", "electricity_import"),
    }


async def test_cost_from_your_tariff(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    options = {**TARIFF, "cost_source": {"electricity_import": "tariff"}}
    await _setup_with_options(hass, aioclient_mock, freezer, options)
    cost = await _stats(hass, COST_SID)
    assert cost[-1]["sum"] == pytest.approx(TARIFF_DAY_GBP + 0.50)
    assert _issue_ids(hass) == []


async def test_changing_the_tariff_rebuilds_cost_history(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup_with_options(hass, aioclient_mock, freezer, {})
    cost = await _stats(hass, COST_SID)
    assert cost[-1]["sum"] == pytest.approx(GLOW_DAY_GBP)  # no tariff: no standing charge

    hass.config_entries.async_update_entry(
        entry, options={**TARIFF, "cost_source": {"electricity_import": "tariff"}}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)

    cost = await _stats(hass, COST_SID)
    assert cost[-1]["sum"] == pytest.approx(TARIFF_DAY_GBP + 0.50)
    usage = await _stats(hass, ELEC_SID)
    assert usage[-1]["sum"] == pytest.approx(48.0)


async def test_a_future_price_change_keeps_the_cost_history(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup_with_options(hass, aioclient_mock, freezer, TARIFF)
    cost_before = await _stats(hass, COST_SID)
    assert cost_before

    rise = {**TARIFF["tariffs"]["electricity_import"][0], "start": "2027-04-01", "unit_rate": 33.0}
    with patch.object(StatisticsImporter, "_clear_statistics") as recorder:
        hass.config_entries.async_update_entry(
            entry,
            options={
                "tariffs": {"electricity_import": [*TARIFF["tariffs"]["electricity_import"], rise]}
            },
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        recorder.assert_not_called()
    await async_wait_recording_done(hass)
    assert await _stats(hass, COST_SID) == cost_before
    # The new period is in use: the entry was reloaded with it.
    periods = entry.runtime_data.importer.summaries[
        next(iter(entry.runtime_data.importer.summaries))
    ].periods
    assert [p.start.isoformat() for p in periods] == ["2026-01-01", "2027-04-01"]


async def test_new_password_does_not_rebuild_cost_history(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    """A new password fires the update listeners too, but it isn't a tariff change."""
    entry = await _setup_with_options(hass, aioclient_mock, freezer, TARIFF)
    cost_before = await _stats(hass, COST_SID)
    assert cost_before

    with patch.object(StatisticsImporter, "_clear_statistics") as recorder:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_PASSWORD: "a-new-password"}
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        recorder.assert_not_called()
    assert entry.data[CONF_PASSWORD] == "a-new-password"
    assert await _stats(hass, COST_SID) == cost_before


async def test_standing_charge_from_glow_when_no_tariff_entered(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    """Glowmarkt's tariff history: 55.5p from 12 Oct 2026, 52.5p from 20 Oct."""
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to(datetime(2026, 10, 21, 10, 10, tzinfo=UTC))
    first = datetime(2026, 10, 19, tzinfo=UTC)  # BST: local midnight is 23:00 UTC
    _mock_glow(
        aioclient_mock,
        _half_hours(first, [1.0] * 96),
        _half_hours(first, [7.5] * 96),
        first=first,
        tariff_list=load_fixture("tariff_list_elec_cost.json"),
    )
    await _setup(hass)
    cost = await _stats(hass, COST_SID)
    by_start = {datetime.fromtimestamp(r["start"], UTC): r["state"] for r in cost}
    # 19 Oct (55.5p) is charged in its first hour with data, 00:00 UTC;
    # 20 Oct (52.5p) at local midnight, 23:00 UTC on the 19th.
    assert by_start[first] == pytest.approx(2 * 0.075 + 0.555)
    assert by_start[datetime(2026, 10, 19, 23, tzinfo=UTC)] == pytest.approx(2 * 0.075 + 0.525)
    # The last hour, 23:00 UTC on the 20th, is already 21 Oct locally: a third charge.
    assert cost[-1]["sum"] == pytest.approx(96 * 0.075 + 0.555 + 2 * 0.525)


async def _change_options(
    hass: HomeAssistant, entry: MockConfigEntry, options: dict[str, Any], mode: str | None
) -> None:
    if mode:
        entry.runtime_data.importer.reprice_mode = mode
    hass.config_entries.async_update_entry(entry, options=options)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


async def test_a_started_period_is_repriced_from_its_day_and_earlier_days_kept(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    """Editing a period that started today re-prices from then; nothing is cleared."""
    entry = await _setup_with_options(hass, aioclient_mock, freezer, TARIFF)
    store = entry.runtime_data.importer.reprice
    new_period = {**TARIFF["tariffs"]["electricity_import"][0], "start": "2026-11-03"}
    with patch.object(StatisticsImporter, "_clear_statistics") as recorder:
        await _change_options(hass, entry, {"tariffs": {"electricity_import": [new_period]}}, None)
        recorder.assert_not_called()
    store = entry.runtime_data.importer.reprice  # the entry was reloaded
    assert not store._since


async def test_choosing_to_keep_the_past_records_nothing(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup_with_options(hass, aioclient_mock, freezer, {})
    cost_before = await _stats(hass, COST_SID)
    with patch.object(StatisticsImporter, "_clear_statistics") as recorder:
        await _change_options(
            hass, entry, {**TARIFF, "cost_source": {"electricity_import": "glow"}}, "keep"
        )
        recorder.assert_not_called()
    assert entry.runtime_data.importer.reprice_mode is None
    assert not entry.runtime_data.importer.reprice._since
    assert cost_before


async def test_choosing_rebuild_clears_cost_history(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _setup_with_options(hass, aioclient_mock, freezer, TARIFF)
    new_period = {**TARIFF["tariffs"]["electricity_import"][0], "start": "2026-11-03"}
    with patch.object(StatisticsImporter, "_clear_statistics") as recorder:
        await _change_options(hass, entry, {"tariffs": {"electricity_import": [new_period]}}, "all")
        recorder.assert_called_once()


@pytest.fixture
def no_pause() -> Any:
    """Long fetches wait a second between requests; tests needn't."""
    original = GlowmarktClient.get_readings_chunked

    async def quick(self: GlowmarktClient, *args: Any, **kwargs: Any) -> list[Reading]:
        kwargs["pause"] = 0
        return await original(self, *args, **kwargs)

    with patch.object(GlowmarktClient, "get_readings_chunked", quick):
        yield


def _ranged(first: datetime, values: list[float | None]) -> Any:
    """Answer a readings request with only the half hours inside its from/to."""

    async def answer(method: str, url: Any, _data: Any) -> AiohttpClientMockResponse:
        lo = datetime.fromisoformat(url.query["from"]).replace(tzinfo=UTC)
        hi = datetime.fromisoformat(url.query["to"]).replace(tzinfo=UTC)
        data = [
            [int((first + timedelta(minutes=30 * i)).timestamp()), v]
            for i, v in enumerate(values)
            if lo <= first + timedelta(minutes=30 * i) <= hi
        ]
        return AiohttpClientMockResponse(method, url, json={"data": data})

    return answer


async def _gap_setup(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    options: dict[str, Any] | None = None,
) -> tuple[MockConfigEntry, datetime, list[float | None]]:
    """A nine-day-old gap that Glowmarkt fills in later."""
    freezer.move_to(datetime(2026, 11, 12, 13, 10, tzinfo=UTC))
    first = datetime(2026, 11, 3, 10, tzinfo=UTC)
    count = 2 * 24 * 9 + 6
    values: list[float | None] = [1.0] * count
    values[4] = values[5] = None
    _mock_glow(aioclient_mock, _ranged(first, values), _ranged(first, [10.0] * count), first=first)
    entry = await _setup(hass, options)
    entry.runtime_data.importer.chunk_pause = 0
    return entry, first, values


async def _fill_gap(
    aioclient_mock: AiohttpClientMocker, first: datetime, values: list[float | None]
) -> None:
    aioclient_mock.clear_requests()
    filled = [1.0 if v is None else v for v in values]
    _mock_glow(
        aioclient_mock,
        _ranged(first, filled),
        _ranged(first, [10.0] * len(filled)),
        first=first,
    )


async def test_an_old_gap_is_ignored_unless_rechecking_is_on(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    no_pause: None,
) -> None:
    entry, first, values = await _gap_setup(hass, aioclient_mock, freezer)
    before = await _stats(hass, ELEC_SID)
    await _fill_gap(aioclient_mock, first, values)
    await entry.runtime_data.importer.async_update()
    await async_wait_recording_done(hass)
    assert await _stats(hass, ELEC_SID) == before  # older than the 7-day re-read


async def test_rechecking_fills_an_old_gap_once_a_day(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    no_pause: None,
) -> None:
    entry, first, values = await _gap_setup(hass, aioclient_mock, freezer, {"recheck_days": 30})
    before = await _stats(hass, ELEC_SID)
    await _fill_gap(aioclient_mock, first, values)
    importer = entry.runtime_data.importer
    # Setting up checked once already, so force the pass that is due a day later
    # (moving the clock a day trips the recorder's own teardown, so we don't).
    await async_wait_recording_done(hass)
    await importer.async_recheck_now()
    await async_wait_recording_done(hass)
    after = await _stats(hass, ELEC_SID)
    assert len(after) == len(before) + 1
    assert after[-1]["sum"] == pytest.approx(before[-1]["sum"] + 2)

    # Done: the same day it isn't repeated, and a day later it is.
    calls = len(aioclient_mock.mock_calls)
    await importer.async_update()
    assert len(aioclient_mock.mock_calls) - calls < 6  # just the ordinary re-read
    usage = next(
        r for r in entry.runtime_data.virtual_entities[0].resources if r.resource_id == ELEC
    )
    now = dt_util.utcnow()
    assert importer._recheck_window(usage, now) is None
    assert importer._recheck_window(usage, now + timedelta(days=1)) is not None


async def test_recheck_now_action_runs_it_straight_away(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    no_pause: None,
) -> None:
    _entry, first, values = await _gap_setup(hass, aioclient_mock, freezer, {"recheck_days": 90})
    before = await _stats(hass, ELEC_SID)
    await _fill_gap(aioclient_mock, first, values)
    await hass.services.async_call(DOMAIN, "recheck_gaps", {}, blocking=True)
    await async_wait_recording_done(hass)
    assert len(await _stats(hass, ELEC_SID)) == len(before) + 1


async def test_recheck_now_waits_for_a_running_import_and_reports_failure(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    no_pause: None,
) -> None:
    entry, _first, _values = await _gap_setup(hass, aioclient_mock, freezer, {"recheck_days": 90})
    importer = entry.runtime_data.importer
    release = asyncio.Event()
    passes: list[str] = []

    async def slow_import() -> None:
        passes.append("pass")
        if len(passes) == 1:
            await release.wait()

    with patch.object(importer, "_import_all", slow_import):
        running = hass.async_create_task(importer.async_update())
        await asyncio.sleep(0)
        check = hass.async_create_task(importer.async_recheck_now())
        await asyncio.sleep(0)
        assert passes == ["pass"]  # waiting, not skipped
        release.set()
        assert await check is True
        await running
    assert passes == ["pass", "pass"]

    with (
        patch.object(importer, "_import_all", side_effect=GlowmarktConnectionError("timed out")),
        pytest.raises(HomeAssistantError),
    ):
        await hass.services.async_call(DOMAIN, "recheck_gaps", {}, blocking=True)


async def test_clearing_cost_history_waits_for_a_running_import(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    """An import in progress can't write its last days back after the history is cleared."""
    from custom_components.uk_smart_meter_statistics.tariff import Reprice

    entry = await _setup_with_options(hass, aioclient_mock, freezer, TARIFF)
    importer = entry.runtime_data.importer
    entity = entry.runtime_data.virtual_entities[0]
    usage = next(r for r in entity.resources if r.resource_id == ELEC)
    cost = next(r for r in entity.resources if r.resource_id == ELEC_COST)
    order: list[str] = []
    release = asyncio.Event()

    async def slow_import() -> None:
        order.append("import started")
        await release.wait()
        order.append("import finished")

    async def arrange(*_args: Any) -> None:
        order.append("arranged")

    plan = [(PAIRINGS[0], [(entity, usage, cost)], Reprice(clear=True, since=None))]
    with (
        patch.object(importer, "_import_all", slow_import),
        patch.object(importer, "_plans", return_value=plan),
        patch.object(importer.reprice, "async_set_earliest", arrange),
    ):
        running = hass.async_create_task(importer.async_update())
        await asyncio.sleep(0)
        changing = hass.async_create_task(importer.async_options_changed({}, {}))
        await asyncio.sleep(0)
        assert order == ["import started"]  # the rebuild is waiting
        release.set()
        await asyncio.gather(running, changing)
    assert order == ["import started", "import finished", "arranged"]


async def test_an_empty_cost_does_not_repeat_the_full_back_fill(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    no_pause: None,
) -> None:
    """A tariff that starts next year leaves the cost empty; polls must stay short."""
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to(datetime(2026, 11, 4, 10, 10, tzinfo=UTC))
    first = datetime(2026, 10, 1, tzinfo=UTC)
    _mock_glow(
        aioclient_mock,
        _half_hours(DAY, [1.0] * 48),
        _half_hours(DAY, [7.5] * 48),
        first=first,
        glow_cost=False,
    )
    future = {
        "tariffs": {
            "electricity_import": [
                {**TARIFF["tariffs"]["electricity_import"][0], "start": "2027-01-01"}
            ]
        },
        "cost_source": {"electricity_import": "tariff"},
    }
    entry = await _setup(hass, future)
    assert await _stats(hass, TARIFF_COST_SID) == []  # nothing to write yet

    aioclient_mock.clear_requests()
    _mock_glow(
        aioclient_mock,
        _half_hours(DAY, [1.0] * 48),
        _half_hours(DAY, [7.5] * 48),
        first=first,
        glow_cost=False,
    )
    await entry.runtime_data.importer.async_update()
    asked = [
        datetime.fromisoformat(call[1].query["from"]).replace(tzinfo=UTC)
        for call in aioclient_mock.mock_calls
        if "/readings" in str(call[1])
    ]
    assert asked
    assert min(asked) >= datetime(2026, 10, 26, tzinfo=UTC)  # about a week, not since 1 October


async def test_a_cost_with_nothing_to_price_is_not_back_filled_after_a_restart(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    no_pause: None,
) -> None:
    """A meter that went quiet before its tariff began: its cost stays empty for good.

    Without the fix, every restart forgot that and fetched the whole history again.
    """
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to(datetime(2026, 11, 4, 10, 10, tzinfo=UTC))
    first = datetime(2026, 10, 1, tzinfo=UTC)
    _mock_glow(
        aioclient_mock,
        _half_hours(DAY, [1.0] * 48),
        _half_hours(DAY, [7.5] * 48),
        first=first,
        glow_cost=False,
    )
    later = {
        "tariffs": {
            "electricity_import": [
                {**TARIFF["tariffs"]["electricity_import"][0], "start": "2026-11-20"}
            ]
        },
        "cost_source": {"electricity_import": "tariff"},
    }
    entry = await _setup(hass, later)
    await async_wait_recording_done(hass)
    assert await _stats(hass, TARIFF_COST_SID) == []

    aioclient_mock.clear_requests()
    _mock_glow(
        aioclient_mock,
        _half_hours(DAY, [1.0] * 48),
        _half_hours(DAY, [7.5] * 48),
        first=first,
        glow_cost=False,
    )
    assert await hass.config_entries.async_reload(entry.entry_id)  # like a restart
    await hass.async_block_till_done(wait_background_tasks=True)
    asked = [
        datetime.fromisoformat(call[1].query["from"]).replace(tzinfo=UTC)
        for call in aioclient_mock.mock_calls
        if "/readings" in str(call[1])
    ]
    assert asked
    assert min(asked) >= datetime(2026, 10, 26, tzinfo=UTC)  # about a week, not since 1 October
    activity = [e["message"] for e in entry.runtime_data.importer.activity.newest_first()]
    assert not any(m.startswith("Fetching all history") for m in activity[:3])


async def test_a_deleted_statistic_is_back_filled_again(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    no_pause: None,
) -> None:
    """A statistic cleared while running (or a new database) gets all its history back."""
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to(datetime(2026, 11, 4, 10, 10, tzinfo=UTC))
    first = datetime(2026, 10, 1, tzinfo=UTC)
    _mock_glow(
        aioclient_mock, _half_hours(DAY, [1.0] * 48), _half_hours(DAY, [7.5] * 48), first=first
    )
    entry = await _setup(hass)
    assert await _stats(hass, ELEC_SID)

    get_instance(hass).async_clear_statistics([ELEC_SID])
    await async_wait_recording_done(hass)
    aioclient_mock.clear_requests()
    _mock_glow(
        aioclient_mock, _half_hours(DAY, [1.0] * 48), _half_hours(DAY, [7.5] * 48), first=first
    )
    await entry.runtime_data.importer.async_update()
    asked = [
        datetime.fromisoformat(call[1].query["from"]).replace(tzinfo=UTC)
        for call in aioclient_mock.mock_calls
        if "/readings" in str(call[1])
    ]
    assert min(asked) <= first  # from the first reading again, not just the last week


@pytest.mark.parametrize(
    ("days", "expected"),
    [(390, 1000.0), (410, 1000.0), (800, 1000.0), (None, 0.0)],
)
async def test_running_total_survives_a_long_silence(
    hass: HomeAssistant, days: int | None, expected: float
) -> None:
    """The total carries on after any silence, not only up to 400 days."""
    sid = f"{DOMAIN}:silence"
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    meta = {
        "source": DOMAIN,
        "statistic_id": sid,
        "name": "x",
        "has_sum": True,
        "mean_type": 0,
        "unit_of_measurement": "kWh",
        "unit_class": "energy",
    }
    if days is not None:
        rows = [
            {"start": now - timedelta(days=days, hours=1), "state": 1, "sum": 999.0},
            {"start": now - timedelta(days=days), "state": 1, "sum": 1000.0},
            # A later row must not count: only rows before ``now`` do.
            {"start": now + timedelta(hours=1), "state": 1, "sum": 5000.0},
        ]
        async_add_external_statistics(hass, meta, rows)  # type: ignore[arg-type]
    await async_wait_recording_done(hass)
    importer = StatisticsImporter.__new__(StatisticsImporter)
    importer.hass = hass
    assert await importer._sum_before(sid, now) == expected
