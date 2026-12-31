"""Cost history through tariff changes: what is kept, what is priced again.

Forty days of usage (1 kWh each half hour, so 48 kWh a day) and Glowmarkt's
cost at 10p a half hour (£4.80 a day before the standing charge).
"""

from __future__ import annotations

import itertools
import re
from datetime import UTC, datetime
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from .conftest import load_fixture
from .helpers import BASE, mock_account
from .test_statistics import (
    COST_SID,
    ELEC_COST,
    ELEC_SID,
    _change_options,
    _issue_ids,
    _mock_glow,
    _ranged,
    _setup,
    _stats,
    no_pause,  # noqa: F401 (a fixture)
)

FIRST = datetime(2026, 11, 1, tzinfo=UTC)
NOW = datetime(2026, 12, 10, 12, 10, tzinfo=UTC)
COUNT = 48 * 40
TODAY = "2026-12-10"

pytestmark = pytest.mark.usefixtures("no_pause")


def _period(start: str, rate: float, standing: float = 50.0) -> dict[str, Any]:
    return {"start": start, "standing_charge": standing, "unit_rate": rate}


def _options(
    periods: list[dict[str, Any]], source: str = "glow", recheck: int = 0
) -> dict[str, Any]:
    return {
        "tariffs": {"electricity_import": periods},
        "cost_source": {"electricity_import": source},
        "recheck_days": recheck,
    }


def _glow(
    mocked: AiohttpClientMocker, usage: list[float | None] | None = None, tariff_list: Any = None
) -> None:
    _mock_glow(
        mocked,
        _ranged(FIRST, usage or [1.0] * COUNT),
        _ranged(FIRST, [10.0] * COUNT),
        first=FIRST,
        tariff_list=tariff_list,
    )


async def _start(
    hass: HomeAssistant,
    mocked: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    options: dict[str, Any],
    tariff_list: Any = None,
) -> MockConfigEntry:
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to(NOW)
    _glow(mocked, tariff_list=tariff_list)
    return await _setup(hass, options)


async def _poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.importer.async_update()
    await async_wait_recording_done(hass)


async def _days(hass: HomeAssistant) -> dict[str, float]:
    """Cost per UTC day (the same as the local day here, in GMT)."""
    days: dict[str, float] = {}
    for row in await _stats(hass, COST_SID):
        day = datetime.fromtimestamp(row["start"], UTC).date().isoformat()
        days[day] = round(days.get(day, 0.0) + row["state"], 2)
    return days


async def _drops(hass: HomeAssistant) -> list[str]:
    """Hours where the running total goes down."""
    rows = await _stats(hass, COST_SID)
    return [
        datetime.fromtimestamp(b["start"], UTC).isoformat()
        for a, b in itertools.pairwise(rows)
        if b["sum"] < a["sum"] - 1e-6
    ]


@pytest.mark.parametrize("recheck", [0, 30])
async def test_only_from_now_on_keeps_every_past_day(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    recheck: int,
) -> None:
    """The re-read (and the older-gap re-check) must not price past days again."""
    entry = await _start(
        hass, aioclient_mock, freezer, _options([_period("2026-01-01", 30.0)], "tariff", recheck)
    )
    before = await _days(hass)
    assert before["2026-12-05"] == 14.9  # 48 x 30p + 50p
    new = _options([_period("2026-01-01", 60.0)], "tariff", recheck)
    await _change_options(hass, entry, new, "keep")
    after = await _days(hass)
    assert {day: after[day] for day in before if day < TODAY} == {
        day: cost for day, cost in before.items() if day < TODAY
    }
    assert after[TODAY] > before[TODAY]  # today is at the new price
    assert not await _drops(hass)


async def test_only_from_now_on_prices_a_late_reading_at_the_old_price(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    usage: list[float | None] = [1.0] * COUNT
    late = int((datetime(2026, 12, 8, 10, tzinfo=UTC) - FIRST).total_seconds() // 1800)
    usage[late] = usage[late + 1] = None  # 10:00 to 11:00 on 8 December not in yet
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to(NOW)
    _glow(aioclient_mock, usage)
    entry = await _setup(hass, _options([_period("2026-01-01", 30.0)], "tariff"))
    assert (await _days(hass))["2026-12-08"] == 14.3  # one hour short
    await _change_options(hass, entry, _options([_period("2026-01-01", 60.0)], "tariff"), "keep")

    aioclient_mock.clear_requests()
    _glow(aioclient_mock)  # the missing hour arrives
    await _poll(hass, entry)
    assert (await _days(hass))["2026-12-08"] == 14.9  # at 30p, not 60p
    assert not await _drops(hass)


async def test_only_from_now_on_when_moving_to_your_tariff(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Switching from Glowmarkt's cost to a tariff that started two days ago."""
    entry = await _start(hass, aioclient_mock, freezer, _options([]))
    before = await _days(hass)
    await _change_options(hass, entry, _options([_period("2026-12-08", 30.0)], "tariff"), "keep")
    after = await _days(hass)
    assert after["2026-12-08"] == before["2026-12-08"]
    assert after["2026-12-09"] == before["2026-12-09"]
    assert not await _drops(hass)


async def test_pricing_from_a_day_after_only_from_now_on_prices_those_days_again(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await _start(
        hass, aioclient_mock, freezer, _options([_period("2026-01-01", 30.0)], "tariff")
    )
    await _change_options(hass, entry, _options([_period("2026-01-01", 60.0)], "tariff"), "keep")
    corrected = [_period("2026-01-01", 60.0), _period("2026-12-05", 40.0)]
    await _change_options(hass, entry, _options(corrected, "tariff"), "from")
    after = await _days(hass)
    assert after["2026-12-04"] == 14.9  # still 30p: before the corrected day
    assert after["2026-12-05"] == 19.7  # 48 x 40p + 50p
    assert not await _drops(hass)


async def test_a_first_tariff_keeps_glowmarkts_standing_charge_before_it(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    tariff_list = load_fixture("tariff_list_elec_cost.json")
    entry = await _start(hass, aioclient_mock, freezer, _options([]), tariff_list)
    before = await _days(hass)
    assert before["2026-11-10"] > 4.8  # Glowmarkt's standing charge is in
    await _change_options(hass, entry, _options([_period("2026-12-01", 30.0)]), "from")
    after = await _days(hass)
    assert after["2026-11-10"] == before["2026-11-10"]
    assert after["2026-12-05"] == 5.3  # Glowmarkt's £4.80 + your 50p


async def test_your_tariff_starting_later_keeps_glowmarkts_cost_until_then(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await _start(hass, aioclient_mock, freezer, _options([_period("2027-04-01", 30.0)]))
    before = await _days(hass)
    await _change_options(hass, entry, _options([_period("2027-04-01", 30.0)], "tariff"), "all")
    assert await _days(hass) == before


async def test_a_failed_tariff_request_writes_no_cost_and_tries_again(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Without Glowmarkt's standing charges, no cost is written (or counted as done)."""
    tariff_list = load_fixture("tariff_list_elec_cost.json")
    aioclient_mock.get(
        f"{BASE}/resource/{ELEC_COST}/tariff-list", status=429, json={"error": "slow down"}
    )
    entry = await _start(hass, aioclient_mock, freezer, _options([]), tariff_list)
    assert await _days(hass) == {}

    aioclient_mock.clear_requests()
    _glow(aioclient_mock, tariff_list=tariff_list)
    freezer.move_to(datetime(2026, 12, 10, 13, 10, tzinfo=UTC))
    await _poll(hass, entry)
    days = await _days(hass)
    assert min(days) == "2026-11-01"  # the whole history, not just the last week
    assert days["2026-11-10"] == days["2026-12-08"] > 4.8


async def test_rebuild_keeps_the_costs_of_a_meter_glowmarkt_refuses(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await _start(hass, aioclient_mock, freezer, _options([_period("2026-01-01", 30.0)]))
    before = await _days(hass)
    aioclient_mock.clear_requests()
    mock_account(aioclient_mock, entities=load_fixture("virtualentity.json")[:1])
    aioclient_mock.get(re.compile("/resource/"), status=401)
    await _poll(hass, entry)
    assert entry.runtime_data.importer.refused

    await _change_options(hass, entry, _options([_period("2026-01-01", 30.0, 51.0)]), "all")
    assert await _days(hass) == before
    activity = [e["message"] for e in entry.runtime_data.importer.activity.newest_first()]
    assert any("cost history is kept" in message for message in activity)

    # Glowmarkt shares the data again: now the rebuild happens.
    aioclient_mock.clear_requests()
    _glow(aioclient_mock)
    entry.runtime_data.importer.refused.clear()  # rather than waiting a day
    await _poll(hass, entry)
    after = await _days(hass)
    assert min(after) == "2026-11-01"
    assert after["2026-11-10"] == before["2026-11-10"] + 0.01  # the new 51p standing charge
    assert not await _drops(hass)


async def test_hours_glowmarkt_takes_back_keep_their_stored_values(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _start(hass, aioclient_mock, freezer, _options([]))
    usage: list[float | None] = [1.0] * COUNT
    gone = int((datetime(2026, 12, 8, 10, tzinfo=UTC) - FIRST).total_seconds() // 1800)
    for i in range(gone, gone + 6):  # 10:00 to 13:00 on 8 December
        usage[i] = None
    aioclient_mock.clear_requests()
    _glow(aioclient_mock, usage)
    await _poll(hass, entry)
    rows = await _stats(hass, ELEC_SID)
    assert all(b["sum"] >= a["sum"] for a, b in itertools.pairwise(rows))
    assert rows[-1]["sum"] == pytest.approx(sum(r["state"] for r in rows))


async def test_removing_the_tariff_clears_the_cost_warning(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    entry = await _start(hass, aioclient_mock, freezer, _options([_period("2026-01-01", 30.0)]))
    assert any("cost_mismatch" in issue for issue in _issue_ids(hass))
    await _change_options(hass, entry, _options([]), "from")
    assert not any("cost_mismatch" in issue for issue in _issue_ids(hass))
