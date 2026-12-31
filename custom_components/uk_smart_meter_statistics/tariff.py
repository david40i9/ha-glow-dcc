"""Your own tariff: dated periods with a standing charge and up to two rates.

Glowmarkt's half-hourly cost is used first, but it is often priced from the
wrong tariff (for example a time-of-use tariff priced at one flat rate). A
tariff entered here is used to:

* add the daily standing charge, which Glowmarkt's half-hourly cost leaves out;
* check Glowmarkt's cost each day, and warn when they disagree;
* price usage instead of Glowmarkt, if you switch a meter to "your tariff".

Rates are entered in pence and worked out in pounds. Time windows and days
follow Home Assistant's time zone, so 23:00 means 23:00 on the clock in both
GMT and BST.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

from .api import Reading

# Keys used in the config entry options.
OPT_TARIFFS = "tariffs"
OPT_COST_SOURCE = "cost_source"
SOURCE_GLOW = "glow"
SOURCE_TARIFF = "tariff"

# A day's Glowmarkt cost and the tariff's cost may differ by this much before
# we warn: whichever is bigger of 5% or 10p.
MISMATCH_FRACTION = 0.05
MISMATCH_MIN_GBP = 0.10


@dataclass(frozen=True, slots=True)
class TariffPeriod:
    """One tariff, in force from ``start`` until the next period starts."""

    start: date
    standing_charge: float  # pence per day
    unit_rate: float  # pence per kWh (the peak/standard rate)
    offpeak_rate: float | None = None
    offpeak_start: time | None = None
    offpeak_end: time | None = None

    @property
    def has_offpeak(self) -> bool:
        return (
            self.offpeak_rate is not None
            and self.offpeak_start is not None
            and self.offpeak_end is not None
        )

    def rate_at(self, local: time) -> float:
        """Pence per kWh for a half hour starting at this local clock time."""
        if not self.has_offpeak:
            return self.unit_rate
        assert self.offpeak_start is not None
        assert self.offpeak_end is not None
        assert self.offpeak_rate is not None
        start, end = self.offpeak_start, self.offpeak_end
        if start <= end:
            return self.offpeak_rate if start <= local < end else self.unit_rate
        # The window runs past midnight, e.g. 23:00 to 06:00.
        return self.offpeak_rate if (local >= start or local < end) else self.unit_rate

    def to_dict(self) -> dict[str, Any]:
        """For storing in the config entry options (JSON)."""
        data: dict[str, Any] = {
            "start": self.start.isoformat(),
            "standing_charge": self.standing_charge,
            "unit_rate": self.unit_rate,
        }
        if self.has_offpeak:
            assert self.offpeak_start is not None
            assert self.offpeak_end is not None
            data["offpeak_rate"] = self.offpeak_rate
            data["offpeak_start"] = self.offpeak_start.strftime("%H:%M")
            data["offpeak_end"] = self.offpeak_end.strftime("%H:%M")
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TariffPeriod:
        def _time(value: Any) -> time | None:
            return time.fromisoformat(value) if value else None

        offpeak = data.get("offpeak_rate")
        return cls(
            start=date.fromisoformat(data["start"]),
            standing_charge=float(data["standing_charge"]),
            unit_rate=float(data["unit_rate"]),
            offpeak_rate=float(offpeak) if offpeak is not None else None,
            offpeak_start=_time(data.get("offpeak_start")),
            offpeak_end=_time(data.get("offpeak_end")),
        )

    def describe(self) -> str:
        """Short label for menus, e.g. 'from 2026-10-20: 32.0p, 7.5p 23:00-06:00'."""
        text = f"from {self.start.isoformat()}: {self.unit_rate:g}p/kWh"
        if self.has_offpeak:
            assert self.offpeak_start is not None
            assert self.offpeak_end is not None
            text += f", {self.offpeak_rate:g}p {self.offpeak_start:%H:%M}-{self.offpeak_end:%H:%M}"
        return f"{text}, {self.standing_charge:g}p/day"


def periods_from_options(options: Mapping[str, Any], series_key: str) -> list[TariffPeriod]:
    """The tariff periods stored for one meter, oldest first."""
    raw = options.get(OPT_TARIFFS, {}).get(series_key, [])
    return sorted((TariffPeriod.from_dict(item) for item in raw), key=lambda p: p.start)


@dataclass(frozen=True, slots=True)
class Reprice:
    """What a change of options means for the cost history already written.

    ``since`` is the first day whose price changed: only the days from then
    on are priced again, and earlier days are kept. ``clear`` is the fallback
    for the rare change that would leave hours without a cost: the cost
    history for that meter is cleared and built again from the first reading.
    """

    clear: bool = False
    since: date | None = None


def uses_tariff(period: TariffPeriod | None, source: str, glow_cost: bool) -> bool:
    """Whether a day is priced from your tariff rather than Glowmarkt's cost.

    Only a day that one of your periods covers can be. Before your first
    period, Glowmarkt's cost is used (if Glowmarkt has one for the meter), so
    choosing "your tariff" with a period that starts later loses nothing.
    """
    return period is not None and (source == SOURCE_TARIFF or not glow_cost)


def _pricing(
    options: Mapping[str, Any], key: str, glow_cost: bool, day: date
) -> tuple[bool, TariffPeriod | None]:
    """Everything that decides how one day is priced, for comparing two settings.

    The standing charge is your period's, or Glowmarkt's on days before your
    first period, so the period in force says which one too.
    """
    period = period_for(periods_from_options(options, key), day)
    source = options.get(OPT_COST_SOURCE, {}).get(key, SOURCE_GLOW)
    return uses_tariff(period, source, glow_cost), period


def reprice_plan(
    old: Mapping[str, Any],
    new: Mapping[str, Any],
    key: str,
    today: date,
    *,
    glow_cost: bool,
) -> Reprice:
    """Which of a meter's past days a change of options prices differently.

    Prices only change on the day a period starts (or from the very first day,
    when the cost source changes), so it is enough to compare the old and new
    settings on those days. A period that starts after ``today`` prices no day
    that has already happened.

    ``glow_cost`` says whether Glowmarkt has a cost for the meter: without one,
    your tariff prices it whatever the cost source says.
    """
    old_periods = periods_from_options(old, key)
    new_periods = periods_from_options(new, key)
    boundaries = sorted(
        {date.min, *(p.start for p in old_periods), *(p.start for p in new_periods)}
    )
    since = next(
        (
            day
            for day in boundaries
            if _pricing(old, key, glow_cost, day) != _pricing(new, key, glow_cost, day)
        ),
        None,
    )
    if since is None or since > today:
        return Reprice()
    # Without a Glowmarkt cost, days before your first period have no cost. If
    # such days would now lose a cost they had, start that meter's cost history
    # again, because pricing again can't take rows away.
    if not glow_cost and new_periods and new_periods[0].start > since:
        return Reprice(clear=True)
    return Reprice(since=since)


def period_for(periods: list[TariffPeriod], day: date) -> TariffPeriod | None:
    """The period in force on a local date (periods sorted oldest first)."""
    found = None
    for period in periods:
        if period.start <= day:
            found = period
        else:
            break
    return found


def local_day(hour: datetime, tz: tzinfo) -> date:
    return hour.astimezone(tz).date()


def tariff_cost_hours(
    readings: Iterable[Reading],
    usage_hours: Iterable[datetime],
    periods: list[TariffPeriod],
    tz: tzinfo,
) -> dict[datetime, float]:
    """Usage priced at your tariff, in GBP per UTC hour (unit charges only).

    Only hours in ``usage_hours`` (complete hours) are returned. Hours on days
    with no tariff period are left out.
    """
    wanted = set(usage_hours)
    result: dict[datetime, float] = {}
    for reading in readings:
        if reading.value is None:
            continue
        hour = reading.start.replace(minute=0, second=0, microsecond=0)
        if hour not in wanted:
            continue
        local = reading.start.astimezone(tz)
        period = period_for(periods, local.date())
        if period is None:
            continue
        pence = reading.value * period.rate_at(local.time())
        result[hour] = result.get(hour, 0.0) + pence / 100
    return result


def add_standing_charges(
    cost_hours: dict[datetime, float], periods: list[TariffPeriod], tz: tzinfo
) -> dict[datetime, float]:
    """Add each local day's standing charge to that day's first hour with data.

    Normally that is the hour starting at local midnight. If that hour hasn't
    arrived yet, the charge sits on the day's first hour that has, and moves
    to midnight on a later poll once it arrives.
    """
    first_hour: dict[date, datetime] = {}
    for hour in sorted(cost_hours):
        first_hour.setdefault(local_day(hour, tz), hour)
    result = dict(cost_hours)
    for day, hour in first_hour.items():
        period = period_for(periods, day)
        if period is not None:
            result[hour] += period.standing_charge / 100
    return result


def standing_periods(
    periods: list[TariffPeriod], glow_standing: list[TariffPeriod]
) -> list[TariffPeriod]:
    """Standing charges by day: yours, and Glowmarkt's before your first period."""
    if not periods:
        return glow_standing
    return [p for p in glow_standing if p.start < periods[0].start] + periods


def price_hours(
    readings: Iterable[Reading],
    usage_hours: Mapping[datetime, float],
    glow_hours: Mapping[datetime, float],
    glow_standing: list[TariffPeriod],
    periods: list[TariffPeriod],
    source: str,
    *,
    glow_cost: bool,
    tz: tzinfo,
    days: tuple[date, date] = (date.min, date.max),
) -> dict[datetime, float]:
    """The cost of each complete hour, standing charge included, in GBP.

    A day is priced from your tariff if a period covers it and you chose your
    tariff (or Glowmarkt has no cost), otherwise from Glowmarkt's cost. Only
    hours on local days from ``days[0]`` up to, not including, ``days[1]`` are
    priced.
    """
    lo, hi = days
    wanted = [hour for hour in usage_hours if lo <= local_day(hour, tz) < hi]
    mine = tariff_cost_hours(readings, wanted, periods, tz) if periods else {}
    unit: dict[datetime, float] = {}
    for hour in wanted:
        if uses_tariff(period_for(periods, local_day(hour, tz)), source, glow_cost):
            if hour in mine:
                unit[hour] = mine[hour]
        elif hour in glow_hours:
            unit[hour] = glow_hours[hour]
    standing = standing_periods(periods, glow_standing)
    return add_standing_charges(unit, standing, tz) if standing else unit


def local_midnight(value: datetime, tz: tzinfo) -> datetime:
    """Start of the local day containing ``value``, as an aware datetime."""
    local = value.astimezone(tz)
    return datetime.combine(local.date(), time(0), tzinfo=tz)


def complete_local_days(hours: Iterable[datetime], tz: tzinfo) -> set[date]:
    """Local dates for which every hour (23, 24 or 25 of them) is present."""
    present = set(hours)
    counts: dict[date, int] = {}
    for hour in present:
        day = local_day(hour, tz)
        counts[day] = counts.get(day, 0) + 1
    complete = set()
    for day, count in counts.items():
        start = datetime.combine(day, time(0), tzinfo=tz)
        end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz)
        # Subtract in UTC: Python subtracts same-zone times by the wall clock.
        expected = round((end.astimezone(UTC) - start.astimezone(UTC)).total_seconds() / 3600)
        if count == expected:
            complete.add(day)
    return complete


@dataclass(frozen=True, slots=True)
class DayCheck:
    """Glowmarkt's cost for a day compared with your tariff (unit charges only)."""

    day: date
    glow_gbp: float
    tariff_gbp: float

    @property
    def disagrees(self) -> bool:
        allowed = max(MISMATCH_MIN_GBP, MISMATCH_FRACTION * max(self.glow_gbp, self.tariff_gbp))
        return abs(self.glow_gbp - self.tariff_gbp) > allowed


def compare_days(
    glow_hours: Mapping[datetime, float],
    tariff_hours: Mapping[datetime, float],
    usage_hours: Iterable[datetime],
    tz: tzinfo,
) -> list[DayCheck]:
    """Day-by-day comparison for local days that are complete in both."""
    days = complete_local_days(usage_hours, tz)
    glow: dict[date, float] = {}
    mine: dict[date, float] = {}
    for hour, value in glow_hours.items():
        glow[local_day(hour, tz)] = glow.get(local_day(hour, tz), 0.0) + value
    for hour, value in tariff_hours.items():
        mine[local_day(hour, tz)] = mine.get(local_day(hour, tz), 0.0) + value
    return [
        DayCheck(day, glow[day], mine[day]) for day in sorted(days) if day in glow and day in mine
    ]
