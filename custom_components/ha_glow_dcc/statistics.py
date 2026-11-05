"""Import Glowmarkt half-hourly readings as Home Assistant long-term statistics.

Why statistics, not sensor states: DCC data reaches Glowmarkt hours late, so a
sensor can't say "this kWh happened at 02:30". External statistics are written
for the hour the energy was actually used, which is what the Energy dashboard
needs.

How it works, each poll:

1. For each resource, start from the hour after the last stored statistic, or
   3 days ago, whichever is earlier (late data and gaps that fill in later are
   re-read). With no stored statistics, start from the first reading Glowmarkt
   holds: this is the back-fill.
2. Fetch half-hourly readings up to "now" (rounded down to the half hour, so a
   repeated poll never asks the identical, cached question).
3. Sum the two half hours of each UTC hour. An hour is written only when both
   halves have arrived. Cost resources report missing slots as 0, so a cost
   hour is written only when the matching usage hour is complete.
4. Take the running total just before the window from the recorder, and write
   every complete hour in the window with a fresh running total. Rewriting the
   whole window means an hour that arrives late slots in and every total after
   it is corrected.

Cost: Glowmarkt's half-hourly cost is used by default, plus one standing
charge per local day (Glowmarkt leaves it out of half-hourly cost), taken
from Glowmarkt's tariff history. If you have entered your tariff (see
``tariff.py``), its standing charge is used instead,
Glowmarkt's cost is checked against your tariff every day (a Repairs warning
if they disagree), and a meter can be switched to be priced from your tariff.
Windows start at local midnight so a whole day's cost is always rewritten
together.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import TYPE_CHECKING

from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt as dt_util

from .api import (
    GlowmarktAuthError,
    GlowmarktClient,
    GlowmarktConnectionError,
    GlowmarktConsentError,
    GlowmarktError,
    GlowmarktRequestError,
    Reading,
    Resource,
    VirtualEntity,
)
from .const import (
    CLASSIFIER_ELEC_EXPORT,
    CLASSIFIER_ELEC_IMPORT,
    CLASSIFIER_ELEC_IMPORT_COST,
    CLASSIFIER_GAS,
    CLASSIFIER_GAS_COST,
    DOMAIN,
)
from .tariff import (
    OPT_COST_SOURCE,
    SOURCE_GLOW,
    SOURCE_TARIFF,
    DayCheck,
    TariffPeriod,
    add_standing_charges,
    compare_days,
    local_midnight,
    periods_from_options,
    tariff_cost_hours,
)

if TYPE_CHECKING:
    from . import GlowConfigEntry

_LOGGER = logging.getLogger(__name__)

HOUR = timedelta(hours=1)
HALF_HOUR = timedelta(minutes=30)
REREAD = timedelta(days=3)
GLOW_TARIFF_REFRESH = timedelta(hours=6)
CURRENCY = "GBP"


@dataclass(frozen=True, slots=True)
class Series:
    """One statistic we write, e.g. electricity import usage."""

    key: str
    label: str
    unit: str
    unit_class: str | None


@dataclass(frozen=True, slots=True)
class Pairing:
    """A usage resource and (optionally) the cost resource that goes with it."""

    usage_classifier: str
    cost_classifier: str | None
    usage: Series
    cost: Series | None


PAIRINGS: tuple[Pairing, ...] = (
    Pairing(
        CLASSIFIER_ELEC_IMPORT,
        CLASSIFIER_ELEC_IMPORT_COST,
        Series("electricity_import", "electricity import", UnitOfEnergy.KILO_WATT_HOUR, "energy"),
        Series("electricity_import_cost", "electricity import cost", CURRENCY, None),
    ),
    Pairing(
        CLASSIFIER_ELEC_EXPORT,
        None,
        Series("electricity_export", "electricity export", UnitOfEnergy.KILO_WATT_HOUR, "energy"),
        None,
    ),
    Pairing(
        CLASSIFIER_GAS,
        CLASSIFIER_GAS_COST,
        Series("gas", "gas", UnitOfEnergy.KILO_WATT_HOUR, "energy"),
        Series("gas_cost", "gas cost", CURRENCY, None),
    ),
)


# --------------------------------------------------------------- pure helpers


def statistic_id(series: Series, resource_id: str) -> str:
    """External statistic ID, e.g. ``ha_glow_dcc:electricity_import_0000_...``."""
    object_id = f"{series.key}_{resource_id}".lower().replace("-", "_")
    return f"{DOMAIN}:{object_id}"


def floor_half_hour(value: datetime) -> datetime:
    """Round a UTC time down to the half hour."""
    return value.replace(minute=0 if value.minute < 30 else 30, second=0, microsecond=0)


def floor_hour(value: datetime) -> datetime:
    """Round a UTC time down to the hour."""
    return value.replace(minute=0, second=0, microsecond=0)


def complete_hours(readings: Iterable[Reading], scale: float = 1.0) -> dict[datetime, float]:
    """Sum half-hourly readings into UTC hours, keeping only hours with both halves."""
    halves: dict[datetime, dict[bool, float]] = {}
    for reading in readings:
        if reading.value is None:
            continue
        hour = floor_hour(reading.start)
        halves.setdefault(hour, {})[reading.start.minute >= 30] = reading.value * scale
    return {hour: parts[False] + parts[True] for hour, parts in halves.items() if len(parts) == 2}


def build_rows(hours: dict[datetime, float], base_sum: float) -> list[StatisticData]:
    """Statistic rows with a running total, oldest first."""
    rows: list[StatisticData] = []
    total = base_sum
    for hour in sorted(hours):
        total += hours[hour]
        rows.append(StatisticData(start=hour, state=hours[hour], sum=total))
    return rows


def metadata(series: Series, resource_id: str, property_name: str) -> StatisticMetaData:
    """Recorder metadata for one series."""
    name = f"Glow {series.label}"
    if property_name:
        name = f"{name} ({property_name})"
    return StatisticMetaData(
        mean_type=StatisticMeanType.NONE,
        has_sum=True,
        name=name,
        source=DOMAIN,
        statistic_id=statistic_id(series, resource_id),
        unit_class=series.unit_class,
        unit_of_measurement=series.unit,
    )


# ------------------------------------------------------------------ importer


class StatisticsImporter:
    """Fetches readings and writes statistics for one Bright account."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: GlowConfigEntry,
        client: GlowmarktClient,
        entities: list[VirtualEntity],
        *,
        chunk_pause: float = 1.0,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.client = client
        self.entities = entities
        self.chunk_pause = chunk_pause
        self._lock = asyncio.Lock()
        # Resources whose data Glowmarkt refuses (meter consent lapsed). Skipped
        # until the integration is reloaded, to avoid a login attempt every poll.
        self.refused: set[str] = set()
        self.last_success: datetime | None = None
        # Latest daily cost comparison per meter (for diagnostics).
        self.cost_checks: dict[str, list[DayCheck]] = {}
        # Glowmarkt's standing charge history per cost resource, refreshed
        # every few hours: (fetched at, periods).
        self._glow_standing: dict[str, tuple[datetime, list[TariffPeriod]]] = {}

    def cost_statistic_ids(self) -> list[str]:
        """Every cost statistic this account can write (for a rebuild)."""
        ids = []
        for entity in self.entities:
            by_classifier = {r.classifier: r for r in entity.resources}
            for pairing in PAIRINGS:
                usage = by_classifier.get(pairing.usage_classifier)
                if usage is None or pairing.cost is None:
                    continue
                cost = by_classifier.get(pairing.cost_classifier or "")
                ids.append(statistic_id(pairing.cost, (cost or usage).resource_id))
        return ids

    async def async_update(self, _now: datetime | None = None) -> None:
        """Run one import pass. Overlapping calls are skipped."""
        if self._lock.locked():
            _LOGGER.debug("Previous import still running; skipping this poll")
            return
        async with self._lock:
            try:
                await self._import_all()
            except GlowmarktAuthError:
                _LOGGER.warning("Glowmarkt rejected the saved login; asking for a new password")
                self.entry.async_start_reauth(self.hass)
            except GlowmarktError as err:
                _LOGGER.warning("Glowmarkt import failed, will retry next poll: %s", err)
            else:
                self.last_success = dt_util.utcnow()

    async def _import_all(self) -> None:
        end = floor_half_hour(dt_util.utcnow())
        for entity in self.entities:
            by_classifier = {r.classifier: r for r in entity.resources}
            for pairing in PAIRINGS:
                usage = by_classifier.get(pairing.usage_classifier)
                if usage is None or usage.resource_id in self.refused:
                    continue
                cost = (
                    by_classifier.get(pairing.cost_classifier) if pairing.cost_classifier else None
                )
                try:
                    await self._import_pair(entity, pairing, usage, cost, end)
                except GlowmarktConsentError:
                    _LOGGER.warning(
                        "Glowmarkt refuses data for %s %s; the meter's data consent "
                        "has probably expired. Skipping it until the integration is reloaded",
                        entity.name or "a property",
                        pairing.usage.label,
                    )
                    self.refused.add(usage.resource_id)

    async def _import_pair(
        self,
        entity: VirtualEntity,
        pairing: Pairing,
        usage: Resource,
        cost: Resource | None,
        end: datetime,
    ) -> None:
        tz = dt_util.get_default_time_zone()
        periods = periods_from_options(self.entry.options, pairing.usage.key)
        # The cost statistic is keyed on Glowmarkt's cost resource, or on the
        # usage resource when there is none and your tariff prices it.
        cost_resource = cost or (usage if periods else None)
        sids = [statistic_id(pairing.usage, usage.resource_id)]
        if cost_resource is not None and pairing.cost is not None:
            sids.append(statistic_id(pairing.cost, cost_resource.resource_id))

        start = await self._window_start(sids, usage, end)
        if start is None or start >= end:
            return
        start = local_midnight(start, tz).astimezone(start.tzinfo)

        readings = await self.client.get_readings_chunked(
            usage.resource_id, start, end, pause=self.chunk_pause
        )
        usage_hours = complete_hours(readings)
        await self._write(pairing.usage, usage, entity, usage_hours, start)

        if cost_resource is None or pairing.cost is None:
            return

        glow_hours: dict[datetime, float] = {}
        if cost is not None:
            cost_readings = await self.client.get_readings_chunked(
                cost.resource_id, start, end, pause=self.chunk_pause
            )
            # Pence to pounds; keep only hours whose usage has arrived, because
            # Glowmarkt reports a missing cost as 0.
            glow_hours = {
                hour: value
                for hour, value in complete_hours(cost_readings, scale=0.01).items()
                if hour in usage_hours
            }
        mine = tariff_cost_hours(readings, usage_hours, periods, tz) if periods else {}

        source = self.entry.options.get(OPT_COST_SOURCE, {}).get(pairing.usage.key, SOURCE_GLOW)
        use_mine = bool(periods) and (source == SOURCE_TARIFF or cost is None)
        unit_cost = mine if use_mine else glow_hours
        # The standing charge comes from your tariff if you have entered one,
        # otherwise from Glowmarkt's own tariff history.
        standing = periods or (await self._glow_standing_periods(cost) if cost else [])
        total = add_standing_charges(unit_cost, standing, tz) if standing else unit_cost
        await self._write(pairing.cost, cost_resource, entity, total, start)

        if cost is not None and periods:
            self._check_cost(entity, pairing, glow_hours, mine, usage_hours, tz, source)

    async def _glow_standing_periods(self, cost: Resource) -> list[TariffPeriod]:
        """Glowmarkt's standing charges as tariff periods (standing charge only).

        The earliest one is also used for days before it, because Glowmarkt
        keeps no tariff history from before the account was registered.
        """
        cached = self._glow_standing.get(cost.resource_id)
        now = dt_util.utcnow()
        if cached and now - cached[0] < GLOW_TARIFF_REFRESH:
            return cached[1]
        try:
            history = await self.client.get_standing_charge_history(cost.resource_id)
        except (GlowmarktConnectionError, GlowmarktRequestError) as err:
            _LOGGER.debug("Could not read Glowmarkt's tariff history: %s", err)
            return cached[1] if cached else []
        periods = [
            TariffPeriod(start=date.min if i == 0 else day, standing_charge=pence, unit_rate=0.0)
            for i, (day, pence) in enumerate(history)
        ]
        self._glow_standing[cost.resource_id] = (now, periods)
        return periods

    def _check_cost(
        self,
        entity: VirtualEntity,
        pairing: Pairing,
        glow_hours: dict[datetime, float],
        mine: dict[datetime, float],
        usage_hours: dict[datetime, float],
        tz: tzinfo,
        source: str,
    ) -> None:
        """Compare Glowmarkt's cost with your tariff and raise or clear a warning."""
        checks = compare_days(glow_hours, mine, usage_hours, tz)
        if not checks:
            return
        self.cost_checks[pairing.usage.key] = checks
        issue_id = f"cost_mismatch_{self.entry.entry_id}_{pairing.usage.key}"
        bad = [check for check in checks if check.disagrees]
        if not bad or source == SOURCE_TARIFF:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        worst = max(bad, key=lambda check: abs(check.glow_gbp - check.tariff_gbp))
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="cost_mismatch",
            translation_placeholders={
                "meter": pairing.usage.label,
                "property": entity.name or "your property",
                "day": f"{worst.day.day} {worst.day:%b %Y}",
                "glow": f"£{worst.glow_gbp:.2f}",
                "tariff": f"£{worst.tariff_gbp:.2f}",
                "days": str(len(bad)),
            },
        )

    async def _window_start(
        self, sids: list[str], usage: Resource, end: datetime
    ) -> datetime | None:
        """Where this poll's fetch window begins."""
        last_starts = [await self._last_stat_start(sid) for sid in sids]
        if any(last is None for last in last_starts):
            first = await self.client.get_first_time(usage.resource_id)
            if first is None:
                return None
            _LOGGER.info(
                "Back-filling %s from %s; this can take a few minutes",
                usage.name or usage.classifier,
                first.date(),
            )
            return floor_hour(first)
        oldest_last = min(last for last in last_starts if last is not None)
        reread_from = floor_hour(end - REREAD)
        if oldest_last + HOUR < reread_from:
            # We are more than 3 days behind. Usually that means the meter has
            # stopped sending data (gas since September on one test account), so
            # ask Glowmarkt for its newest reading before re-fetching weeks of
            # empty history every poll.
            newest = await self.client.get_last_time(usage.resource_id)
            if newest is not None and floor_hour(newest) <= oldest_last:
                return None
        return min(reread_from, oldest_last + HOUR)

    async def _write(
        self,
        series: Series,
        resource: Resource,
        entity: VirtualEntity,
        hours: dict[datetime, float],
        start: datetime,
    ) -> None:
        if not hours:
            return
        sid = statistic_id(series, resource.resource_id)
        base = await self._sum_before(sid, start)
        rows = build_rows(hours, base)
        async_add_external_statistics(
            self.hass, metadata(series, resource.resource_id, entity.name), rows
        )
        _LOGGER.debug("Wrote %d hours to %s", len(rows), sid)

    # -------------------------------------------------------- recorder reads

    async def _last_stat_start(self, sid: str) -> datetime | None:
        result = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, sid, False, {"sum"}
        )
        rows = result.get(sid)
        if not rows:
            return None
        return dt_util.utc_from_timestamp(rows[0]["start"])

    async def _sum_before(self, sid: str, start: datetime) -> float:
        """Running total of the last stored hour before ``start`` (0 if none)."""
        for lookback in (timedelta(days=2), timedelta(days=400)):
            result = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period,
                self.hass,
                start - lookback,
                start,
                {sid},
                "hour",
                None,
                {"sum"},
            )
            rows = [
                row
                for row in result.get(sid, [])
                if dt_util.utc_from_timestamp(row["start"]) < start
            ]
            if rows:
                return float(rows[-1].get("sum") or 0.0)
        return 0.0
