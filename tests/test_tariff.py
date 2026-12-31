"""Tests for tariff maths: time windows, BST changes, standing charges, checks."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.uk_smart_meter_statistics.api import Reading
from custom_components.uk_smart_meter_statistics.tariff import (
    DayCheck,
    Reprice,
    TariffPeriod,
    add_standing_charges,
    compare_days,
    complete_local_days,
    period_for,
    periods_from_options,
    reprice_plan,
    tariff_cost_hours,
)

LONDON = ZoneInfo("Europe/London")
TWO_RATE = TariffPeriod(
    start=date(2026, 1, 1),
    standing_charge=50.0,
    unit_rate=30.0,
    offpeak_rate=7.5,
    offpeak_start=time(23, 0),
    offpeak_end=time(6, 0),
)


def half_hours(start: datetime, count: int, kwh: float = 1.0) -> list[Reading]:
    return [Reading(start + timedelta(minutes=30 * i), kwh) for i in range(count)]


@pytest.mark.parametrize(
    ("clock", "rate"),
    [
        (time(22, 30), 30.0),
        (time(23, 0), 7.5),
        (time(0, 0), 7.5),
        (time(5, 30), 7.5),
        (time(6, 0), 30.0),
        (time(12, 0), 30.0),
    ],
)
def test_offpeak_window_past_midnight(clock: time, rate: float) -> None:
    assert TWO_RATE.rate_at(clock) == rate


def test_offpeak_window_within_a_day() -> None:
    period = TariffPeriod(date(2026, 1, 1), 50, 30, 5, time(0, 30), time(4, 30))
    assert period.rate_at(time(0, 0)) == 30
    assert period.rate_at(time(0, 30)) == 5
    assert period.rate_at(time(4, 0)) == 5
    assert period.rate_at(time(4, 30)) == 30


def test_flat_rate() -> None:
    period = TariffPeriod(date(2026, 1, 1), 35.5, 8.5)
    assert not period.has_offpeak
    assert period.rate_at(time(23, 30)) == 8.5


def test_round_trip_and_describe() -> None:
    assert TariffPeriod.from_dict(TWO_RATE.to_dict()) == TWO_RATE
    flat = TariffPeriod(date(2026, 1, 1), 35.5, 8.5)
    assert TariffPeriod.from_dict(flat.to_dict()) == flat
    assert TWO_RATE.describe() == "from 2026-01-01: 30p/kWh, 7.5p 23:00-06:00, 50p/day"


def test_periods_from_options_sorted_and_picked_by_date() -> None:
    later = TariffPeriod(date(2027, 4, 1), 52.0, 33.109, 6.993, time(23), time(6))
    options = {"tariffs": {"electricity_import": [later.to_dict(), TWO_RATE.to_dict()]}}
    periods = periods_from_options(options, "electricity_import")
    assert periods == [TWO_RATE, later]
    assert periods_from_options(options, "gas") == []
    assert period_for(periods, date(2025, 12, 31)) is None
    assert period_for(periods, date(2027, 3, 31)) == TWO_RATE
    assert period_for(periods, date(2027, 4, 1)) == later


def _priced(readings: list[Reading]) -> dict[datetime, float]:
    hours = {r.start.replace(minute=0) for r in readings}
    return tariff_cost_hours(readings, hours, [TWO_RATE], LONDON)


def test_offpeak_follows_the_clock_in_bst() -> None:
    """In summer, 23:00-06:00 on the clock is 22:00-05:00 UTC."""
    readings = half_hours(datetime(2026, 7, 1, 21, tzinfo=UTC), 18)  # 21:00-06:00 UTC
    priced = _priced(readings)
    assert priced[datetime(2026, 7, 1, 21, tzinfo=UTC)] == pytest.approx(0.60)  # 22:00 BST
    assert priced[datetime(2026, 7, 1, 22, tzinfo=UTC)] == pytest.approx(0.15)  # 23:00 BST
    assert priced[datetime(2026, 7, 2, 4, tzinfo=UTC)] == pytest.approx(0.15)  # 05:00 BST
    assert priced[datetime(2026, 7, 2, 5, tzinfo=UTC)] == pytest.approx(0.60)  # 06:00 BST


def test_offpeak_on_the_spring_clock_change() -> None:
    """29 Mar 2026: clocks go forward at 01:00 UTC; off-peak ends 06:00 BST = 05:00 UTC."""
    priced = _priced(half_hours(datetime(2026, 3, 29, 0, tzinfo=UTC), 14))
    offpeak = [h.hour for h, v in sorted(priced.items()) if v == pytest.approx(0.15)]
    assert offpeak == [0, 1, 2, 3, 4]
    assert priced[datetime(2026, 3, 29, 5, tzinfo=UTC)] == pytest.approx(0.60)


def test_offpeak_on_the_autumn_clock_change() -> None:
    """24/25 Oct 2026: off-peak starts 23:00 BST (22:00 UTC), ends 06:00 GMT (06:00 UTC)."""
    priced = _priced(half_hours(datetime(2026, 10, 24, 21, tzinfo=UTC), 20))
    offpeak = [h for h, v in sorted(priced.items()) if v == pytest.approx(0.15)]
    assert offpeak[0] == datetime(2026, 10, 24, 22, tzinfo=UTC)
    assert offpeak[-1] == datetime(2026, 10, 25, 5, tzinfo=UTC)
    assert len(offpeak) == 8  # 7 hours on the clock plus the repeated 01:00


def test_no_period_means_no_price() -> None:
    readings = half_hours(datetime(2025, 12, 31, 0, tzinfo=UTC), 2)
    assert _priced(readings) == {}


def test_standing_charge_once_per_local_day_at_midnight() -> None:
    # 2 Jul 2026 (BST): local midnight is 23:00 UTC on 1 Jul.
    hours = {datetime(2026, 7, 1, 21, tzinfo=UTC) + timedelta(hours=i): 0.0 for i in range(26)}
    with_sc = add_standing_charges(hours, [TWO_RATE], LONDON)
    charged = {h: v for h, v in with_sc.items() if v}
    assert charged == {
        datetime(2026, 7, 1, 21, tzinfo=UTC): pytest.approx(0.5),  # first hour we have of 1 Jul
        datetime(2026, 7, 1, 23, tzinfo=UTC): pytest.approx(0.5),  # midnight 2 Jul
    }


def test_standing_charge_moves_to_first_hour_with_data() -> None:
    hours = {datetime(2026, 11, 3, 2, tzinfo=UTC): 1.0, datetime(2026, 11, 3, 3, tzinfo=UTC): 1.0}
    with_sc = add_standing_charges(hours, [TWO_RATE], LONDON)
    assert with_sc[datetime(2026, 11, 3, 2, tzinfo=UTC)] == pytest.approx(1.5)
    assert with_sc[datetime(2026, 11, 3, 3, tzinfo=UTC)] == pytest.approx(1.0)


def test_complete_local_days_handles_23_and_25_hour_days() -> None:
    spring = [datetime(2026, 3, 29, 0, tzinfo=UTC) + timedelta(hours=i) for i in range(23)]
    autumn = [datetime(2026, 10, 24, 23, tzinfo=UTC) + timedelta(hours=i) for i in range(25)]
    assert complete_local_days(spring, LONDON) == {date(2026, 3, 29)}
    assert complete_local_days(autumn, LONDON) == {date(2026, 10, 25)}
    assert complete_local_days(spring[:-1], LONDON) == set()


@pytest.mark.parametrize(
    ("glow", "mine", "disagrees"),
    [(3.00, 3.10, False), (3.00, 3.20, True), (0.50, 0.58, False), (1.00, 1.20, True)],
)
def test_mismatch_threshold(glow: float, mine: float, disagrees: bool) -> None:
    assert DayCheck(date(2026, 1, 1), glow, mine).disagrees is disagrees


def test_compare_days_only_uses_complete_days() -> None:
    day = [datetime(2026, 11, 3, 0, tzinfo=UTC) + timedelta(hours=i) for i in range(24)]
    partial = [datetime(2026, 11, 4, 0, tzinfo=UTC)]
    glow = dict.fromkeys(day + partial, 0.1)
    mine = dict.fromkeys(day + partial, 0.2)
    checks = compare_days(glow, mine, day + partial, LONDON)
    assert [(c.day, round(c.glow_gbp, 2), round(c.tariff_gbp, 2)) for c in checks] == [
        (date(2026, 11, 3), 2.4, 4.8)
    ]


# ----------------------------------------------- does a change touch the past?

TODAY = date(2026, 11, 15)


def _options(*periods: TariffPeriod, source: str | None = None) -> dict:
    options: dict = {"tariffs": {"electricity_import": [p.to_dict() for p in periods]}}
    if source:
        options["cost_source"] = {"electricity_import": source}
    return options


def _plan(old: dict, new: dict, *, glow_cost: bool = True) -> Reprice:
    return reprice_plan(old, new, "electricity_import", TODAY, glow_cost=glow_cost)


def test_a_future_price_change_leaves_the_past_alone() -> None:
    rise = TariffPeriod(start=date(2027, 4, 1), standing_charge=55.0, unit_rate=33.0)
    assert _plan(_options(TWO_RATE), _options(TWO_RATE, rise)) == Reprice()
    edited = TariffPeriod(start=date(2027, 4, 1), standing_charge=56.0, unit_rate=34.0)
    assert _plan(_options(TWO_RATE, rise), _options(TWO_RATE, edited)) == Reprice()
    assert _plan(_options(TWO_RATE, rise), _options(TWO_RATE)) == Reprice()


def test_editing_a_started_period_reprices_from_its_start() -> None:
    later = TariffPeriod(start=date(2026, 6, 1), standing_charge=50.0, unit_rate=28.0)
    edited = TariffPeriod(start=later.start, standing_charge=50.0, unit_rate=30.0)
    plan = _plan(_options(TWO_RATE, later), _options(TWO_RATE, edited), glow_cost=False)
    assert plan == Reprice(since=later.start)


def test_a_new_period_in_the_past_reprices_from_its_start() -> None:
    new = TariffPeriod(start=date(2026, 10, 1), standing_charge=50.0, unit_rate=28.0)
    plan = _plan(_options(TWO_RATE), _options(TWO_RATE, new), glow_cost=False)
    assert plan == Reprice(since=new.start)


def test_a_different_cost_source_reprices_the_past() -> None:
    # Days before the tariff's first period keep Glowmarkt's cost, so only the
    # days from that period on are priced again.
    plan = _plan(_options(TWO_RATE), _options(TWO_RATE, source="tariff"))
    assert plan == Reprice(since=TWO_RATE.start)
    same = _options(TWO_RATE, source="tariff")
    assert _plan(same, _options(TWO_RATE, source="tariff")) == Reprice()


def test_a_change_that_would_leave_gaps_clears() -> None:
    # Dropping the first period with no Glowmarkt cost to fall back on.
    later = TariffPeriod(start=date(2026, 6, 1), standing_charge=50.0, unit_rate=28.0)
    plan = _plan(_options(TWO_RATE, later), _options(later), glow_cost=False)
    assert plan.clear
