"""Import Glowmarkt half-hourly readings as Home Assistant long-term statistics.

Why statistics, not sensor states: DCC data reaches Glowmarkt hours late, so a
sensor can't say "this kWh happened at 02:30". External statistics are written
for the hour the energy was actually used, which is what the Energy dashboard
needs.

How it works, each poll:

1. For each resource, start from the hour after the last stored statistic, or
   7 days ago, whichever is earlier (late data and gaps that fill in later are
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
import random
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import TYPE_CHECKING, Any, Literal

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
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt as dt_util

from .activity import ERROR, INFO, WARNING, ActivityLog
from .api import (
    Consent,
    GlowmarktAuthError,
    GlowmarktClient,
    GlowmarktConnectionError,
    GlowmarktConsentError,
    GlowmarktError,
    GlowmarktRequestError,
    Reading,
    Resource,
    Tariff,
    VirtualEntity,
)
from .const import (
    CLASSIFIER_ELEC_EXPORT,
    CLASSIFIER_ELEC_IMPORT,
    CLASSIFIER_ELEC_IMPORT_COST,
    CLASSIFIER_GAS,
    CLASSIFIER_GAS_COST,
    DOMAIN,
    NAME_PREFIX,
    OPT_RECHECK_DAYS,
)
from .meter_reading import READING_METERS, MeterReadingStore, estimate
from .reprice import REBUILD, FixedPricesStore, RepriceStore
from .tariff import (
    OPT_COST_SOURCE,
    SOURCE_GLOW,
    SOURCE_TARIFF,
    DayCheck,
    Reprice,
    TariffPeriod,
    compare_days,
    complete_local_days,
    local_day,
    local_midnight,
    period_for,
    periods_from_options,
    price_hours,
    reprice_plan,
    tariff_cost_hours,
)

if TYPE_CHECKING:
    from . import GlowConfigEntry

_LOGGER = logging.getLogger(__name__)

HOUR = timedelta(hours=1)
HALF_HOUR = timedelta(minutes=30)
# Re-read this far back on every poll, to pick up readings that arrive late.
# With the move back to local midnight that is at most 8 days, which still
# fits in one request (the half-hourly limit is 10 days).
REREAD = timedelta(days=7)
# Older gaps are re-checked at most this often, if the option is on.
RECHECK_EVERY = timedelta(days=1)
# What to do with past cost history when a tariff changes (chosen in the options form).
REPRICE_FROM = "from"
REPRICE_KEEP = "keep"
REPRICE_ALL = "all"
# Ask again this often for a meter whose data Glowmarkt refuses.
REFUSED_RETRY = timedelta(days=1)
GLOW_TARIFF_REFRESH = timedelta(hours=6)
CONSENT_REFRESH = timedelta(days=1)
# Warn this long before Glowmarkt's permission to read a meter runs out.
CONSENT_WARNING = timedelta(days=30)
# Warn when a meter's newest reading is older than this.
STALE_AFTER = timedelta(hours=24)
# Glowmarkt can run days behind when it is busy (December 2026: "up to
# several days late but not lost"), so the Repairs warning waits longer than
# the "no new data" sensor before it bothers anyone.
REPAIR_AFTER = timedelta(days=4)
# Days of daily totals kept in memory for the sensors (today and yesterday).
SUMMARY_DAYS = 2
# Glowmarkt asks for catch-up requests up to this many seconds after the half hour.
CATCHUP_MAX_DELAY = 120.0
CURRENCY = "GBP"


def signal_updated(entry_id: str) -> str:
    """Dispatcher signal sent after every import pass."""
    return f"{DOMAIN}_{entry_id}_updated"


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


@dataclass(slots=True)
class MeterSummary:
    """What the sensors show for one meter of one property.

    Daily totals are by local day. Cost includes the standing charge.
    """

    usage: dict[date, float] = field(default_factory=dict)
    cost: dict[date, float] | None = None
    # Local days in ``usage`` (and ``cost``) with every hour in, so the
    # sensors can say whether a day's total is final or still filling in.
    complete_days: set[date] = field(default_factory=set)
    latest: datetime | None = None  # end of the newest half hour received
    periods: list[TariffPeriod] = field(default_factory=list)  # your tariff
    glow_standing: list[TariffPeriod] = field(default_factory=list)
    glow_tariff: Tariff | None = None
    meter_reading: float | None = None  # estimated, kWh
    # The last 24 hours of half-hourly readings up to the newest one received
    # (None where a half hour hasn't arrived), oldest first.
    half_hours: list[Reading] = field(default_factory=list)

    def unit_rate(self, now: datetime, tz: tzinfo) -> float | None:
        """Pence per kWh right now: your tariff if entered, else Glowmarkt's."""
        local = now.astimezone(tz)
        period = period_for(self.periods, local.date())
        if period is not None:
            return period.rate_at(local.time())
        if self.glow_tariff is not None:
            return self.glow_tariff.rate_at(now)
        return None

    def standing_charge(self, now: datetime, tz: tzinfo) -> float | None:
        """Pence per day today: your tariff if entered, else Glowmarkt's."""
        day = local_day(now, tz)
        for periods in (self.periods, self.glow_standing):
            period = period_for(periods, day)
            if period is not None:
                return period.standing_charge
        if self.glow_tariff is not None:
            return self.glow_tariff.standing_charge
        return None

    @property
    def missing_half_hours(self) -> list[datetime]:
        """Half hours in the last 24 that haven't arrived, oldest first."""
        return [r.start for r in self.half_hours if r.value is None]

    def is_stale(self, now: datetime, after: timedelta = STALE_AFTER) -> bool | None:
        """True when the newest reading is older than ``after`` (a day by default)."""
        if self.latest is None:
            return None
        return now - self.latest > after


def daily_totals(hours: dict[datetime, float], tz: tzinfo, since: date) -> dict[date, float]:
    """Hourly values added up by local day, for days from ``since``."""
    days: dict[date, float] = {}
    for hour, value in hours.items():
        day = local_day(hour, tz)
        if day >= since:
            days[day] = days.get(day, 0.0) + value
    return days


def last_day_of_half_hours(readings: Iterable[Reading]) -> list[Reading]:
    """The 48 half hours ending with the newest one that has a value."""
    by_start = {r.start: r.value for r in readings}
    newest = max((start for start, value in by_start.items() if value is not None), default=None)
    if newest is None:
        return []
    starts = [newest - HALF_HOUR * i for i in range(47, -1, -1)]
    return [Reading(start, by_start.get(start)) for start in starts]


def newest_reading_end(readings: Iterable[Reading]) -> datetime | None:
    """End of the newest half hour that has a value."""
    starts = [r.start for r in readings if r.value is not None]
    return max(starts) + HALF_HOUR if starts else None


# --------------------------------------------------------------- pure helpers


def statistic_id(series: Series, resource_id: str) -> str:
    """External statistic ID, e.g. ``uk_smart_meter_statistics:electricity_import_0000_...``."""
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
    name = f"{NAME_PREFIX} {series.label}"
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


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# ------------------------------------------------------------------ importer


class StatisticsImporter:
    """Fetches readings and writes statistics for one Bright account."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: GlowConfigEntry,
        client: GlowmarktClient,
        entities: list[VirtualEntity],
        meter_readings: MeterReadingStore,
        reprice: RepriceStore,
        activity: ActivityLog,
        *,
        fixed: FixedPricesStore | None = None,
        chunk_pause: float = 1.0,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.client = client
        self.entities = entities
        self.meter_readings = meter_readings
        self.reprice = reprice
        # Earlier settings that still price days already gone ("Only from now on").
        self.fixed = fixed or FixedPricesStore(hass, entry.entry_id)
        # Plain-English log of what happened, shown on the Smart meter page.
        self.activity = activity
        # Set by the options form just before it saves; used once.
        self.reprice_mode: str | None = None
        self.chunk_pause = chunk_pause
        self._lock = asyncio.Lock()
        # Resources whose data Glowmarkt refuses (meter consent lapsed), and
        # when each was last tried. They are skipped and tried again once a
        # day, to avoid a login attempt every poll.
        self.refused: dict[str, datetime] = {}
        self.last_success: datetime | None = None
        # For the page's Bright connection tab.
        self.last_attempt: datetime | None = None
        self.last_error: tuple[datetime, str] | None = None
        self.consents: list[Consent] = []
        # Hours written to the database in the current pass, and the meters
        # that had gone quiet at the last check (to log only the changes).
        self._pass_written = 0
        self._quiet: set[tuple[str, str]] = set()
        # Latest daily cost comparison per (property ID, meter key), for diagnostics.
        self.cost_checks: dict[tuple[str, str], list[DayCheck]] = {}
        # Glowmarkt's standing charge history and current tariff per cost
        # resource, refreshed every few hours: (fetched at, value).
        self._glow_standing: dict[str, tuple[datetime, list[TariffPeriod]]] = {}
        self._glow_tariff: dict[str, tuple[datetime, Tariff | None]] = {}
        # What the sensors show, per (property ID, meter key).
        self.summaries: dict[tuple[str, str], MeterSummary] = {}
        # What was last written per statistic: (window start, total before it,
        # hours). Most polls bring nothing new, so the same rows needn't be
        # sent to the database again.
        self._written: dict[str, tuple[datetime, float, dict[datetime, float]]] = {}
        self._consents_checked: datetime | None = None
        # When each usage resource was last re-checked for older gaps.
        self._rechecked: dict[str, datetime] = {}
        # Statistics fetched this session that are still empty (for example a
        # tariff that starts next month): they must not trigger another full
        # back-fill on every poll. One with data leaves the set in ``_write``.
        self._backfilled: set[str] = set()

    def _plans(
        self, old: Mapping[str, Any], new: Mapping[str, Any]
    ) -> list[tuple[Any, list[tuple[VirtualEntity, Resource, Resource | None]], Reprice]]:
        today = dt_util.now().date()
        found = []
        for pairing in PAIRINGS:
            if pairing.cost is None:
                continue
            owners: list[tuple[VirtualEntity, Resource, Resource | None]] = []
            for entity in self.entities:
                by_classifier = {r.classifier: r for r in entity.resources}
                usage = by_classifier.get(pairing.usage_classifier)
                if usage is not None:
                    owners.append((entity, usage, by_classifier.get(pairing.cost_classifier or "")))
            if not owners:
                continue
            plan = reprice_plan(
                old,
                new,
                pairing.usage.key,
                today,
                glow_cost=all(cost is not None for _e, _u, cost in owners),
            )
            found.append((pairing, owners, plan))
        return found

    def would_reprice(self, old: Mapping[str, Any], new: Mapping[str, Any]) -> bool:
        """True if saving ``new`` would alter the cost of any day already gone."""
        return any(plan.clear or plan.since for _p, _o, plan in self._plans(old, new))

    def reprice_effect(
        self, old: Mapping[str, Any], new: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """What saving ``new`` does to days already gone, or None if nothing.

        ``since`` is the first day priced differently (None: the very first
        one). ``rebuild`` means a meter's cost history has to be built again
        from the start, whichever day the change is from.
        """
        plans = [plan for _p, _o, plan in self._plans(old, new) if plan.clear or plan.since]
        if not plans:
            return None
        rebuild = any(plan.clear for plan in plans)
        since = min((plan.since for plan in plans if plan.since), default=date.min)
        return {
            "since": None if rebuild or since == date.min else since.isoformat(),
            "rebuild": rebuild,
        }

    async def async_options_changed(self, old: Mapping[str, Any], new: Mapping[str, Any]) -> None:
        """Your tariff or cost source changed: arrange for the cost history it affects.

        By default only the days from the first one that is priced differently
        are priced again (the next import does it, from the date kept in
        storage); earlier days are kept. A change that would leave hours
        without a cost has that meter's cost history built again. The options
        form can instead pick "keep" (days before today keep the old settings'
        prices, even for readings that arrive late) or "all" (build every
        affected meter's cost history again).

        A rebuild clears the old cost history only once the meter's next
        import has its readings, so a meter Glowmarkt refuses keeps its costs.
        """
        # Wait for an import that is already running, so it can't write its
        # days back over what is arranged here.
        async with self._lock:
            mode, self.reprice_mode = self.reprice_mode, None
            today = dt_util.now().date()
            for pairing, owners, plan in self._plans(old, new):
                if not (plan.clear or plan.since):
                    continue
                key = pairing.usage.key
                if mode == REPRICE_KEEP:
                    await self.fixed.async_fix(key, today, old)
                    continue
                rebuild = plan.clear or mode == REPRICE_ALL
                since = REBUILD if rebuild or plan.since is None else plan.since
                await self.fixed.async_release(key, since)
                for entity, usage, _cost in owners:
                    await self.reprice.async_set_earliest(entity.ve_id, key, since)
                    if rebuild and usage.resource_id in self.refused:
                        self.activity.add(
                            WARNING,
                            f"Glowmarkt refuses {pairing.usage.label} data for "
                            f"{entity.name or 'a property'}, so its cost history is kept "
                            "for now. It is built again once Glowmarkt shares the data.",
                        )

    async def _clear_statistic(self, sid: str) -> None:
        """Clear one statistic before it is built again from the start."""
        await self._clear_statistics([sid])
        self._written.pop(sid, None)

    async def _clear_statistics(self, statistic_ids: list[str]) -> None:
        done: asyncio.Future[None] = self.hass.loop.create_future()

        def _on_done() -> None:  # called from the recorder thread
            self.hass.loop.call_soon_threadsafe(done.set_result, None)

        get_instance(self.hass).async_clear_statistics(statistic_ids, on_done=_on_done)
        await done

    async def async_update(self, _now: datetime | None = None) -> None:
        """Run one import pass. Overlapping calls are skipped."""
        if self._lock.locked():
            _LOGGER.debug("Previous import still running; skipping this poll")
            return
        async with self._lock:
            await self._pass()

    async def _pass(self) -> bool:
        """One import pass, with the lock held. True if it worked."""
        now = dt_util.utcnow()
        self.last_attempt = now
        self._pass_written = 0
        try:
            await self._import_all()
        except GlowmarktAuthError:
            _LOGGER.warning("Glowmarkt rejected the saved login; asking for a new password")
            self.last_error = (now, "Bright rejected the saved email or password")
            self.activity.add(
                ERROR,
                "Bright rejected the saved email or password. "
                "Home Assistant has asked you to sign in again.",
            )
            self.entry.async_start_reauth(self.hass)
        except GlowmarktError as err:
            _LOGGER.warning("Glowmarkt import failed, will retry next poll: %s", err)
            self.last_error = (now, str(err))
            self.activity.add(
                WARNING, f"Couldn't get data from Glowmarkt ({err}). Trying again next poll."
            )
        else:
            self.last_success = now
            self._log_pass()
            return True
        finally:
            async_dispatcher_send(self.hass, signal_updated(self.entry.entry_id))
        return False

    def _log_pass(self) -> None:
        """One line for a successful pass: new data, or nothing new since when."""
        latest = [s.latest for s in self.summaries.values() if s.latest is not None]
        if not latest:
            self.activity.add(INFO, "Checked Glowmarkt: no readings yet.")
            return
        newest = dt_util.as_local(max(latest))
        when = f"{newest:%H:%M} on {newest.day} {newest:%b}"
        if self._pass_written:
            self.activity.add(INFO, f"New readings saved, up to {when}.")
        else:
            self.activity.add(INFO, f"Checked Glowmarkt: nothing new. Newest reading is {when}.")

    async def async_recheck_now(self) -> bool:
        """Re-check older gaps now, whatever the daily schedule says.

        Waits for an import that is already running, rather than skipping, and
        returns whether the re-check worked.
        """
        async with self._lock:
            self._rechecked.clear()
            return await self._pass()

    def _recheck_window(self, usage: Resource, end: datetime) -> datetime | None:
        """Start of the older-gap re-check, if one is due for this meter."""
        days = int(self.entry.options.get(OPT_RECHECK_DAYS, 0) or 0)
        last = self._rechecked.get(usage.resource_id)
        if days <= 0 or (last is not None and end - last < RECHECK_EVERY):
            return None
        return floor_hour(end - timedelta(days=days))

    async def async_catchup(self) -> None:
        """Ask Glowmarkt to fetch the newest readings from the DCC for each meter.

        Glowmarkt's guide says to call this once each half hour, a random
        moment up to two minutes after the half hour, so not every user calls
        at once. It returns straight away and any new data turns up later, in
        time for the next import pass. A failure here doesn't matter: the
        import still reads whatever Glowmarkt has.
        """
        await asyncio.sleep(random.uniform(0, CATCHUP_MAX_DELAY))  # noqa: S311 (not security)
        for entity in self.entities:
            by_classifier = {r.classifier: r for r in entity.resources}
            for pairing in PAIRINGS:
                usage = by_classifier.get(pairing.usage_classifier)
                if usage is None or usage.resource_id in self.refused:
                    continue
                try:
                    await self.client.catchup(usage.resource_id)
                except GlowmarktError as err:
                    _LOGGER.debug("Glowmarkt catch-up request failed: %s", err)

    async def _import_all(self) -> None:
        now = dt_util.utcnow()
        end = floor_half_hour(now)
        # A meter whose request fails mustn't stop the others being read. The
        # first failure is raised at the end, so the pass still counts as failed.
        failed: GlowmarktError | None = None
        for entity in self.entities:
            by_classifier = {r.classifier: r for r in entity.resources}
            for pairing in PAIRINGS:
                usage = by_classifier.get(pairing.usage_classifier)
                if usage is None:
                    continue
                refused_at = self.refused.get(usage.resource_id)
                if refused_at is not None and now - refused_at < REFUSED_RETRY:
                    continue
                cost = (
                    by_classifier.get(pairing.cost_classifier) if pairing.cost_classifier else None
                )
                try:
                    await self._import_pair(entity, pairing, usage, cost, end)
                except GlowmarktConsentError:
                    # Warn the first time only; the daily retries are quiet.
                    _LOGGER.log(
                        logging.WARNING if refused_at is None else logging.DEBUG,
                        "Glowmarkt refuses data for %s %s; the meter's data consent "
                        "has probably expired. Skipping it and trying again once a day",
                        entity.name or "a property",
                        pairing.usage.label,
                    )
                    if refused_at is None:
                        self.activity.add(
                            WARNING,
                            f"Glowmarkt refuses {pairing.usage.label} data for "
                            f"{entity.name or 'a property'}; its data consent has probably "
                            "expired. Trying again once a day.",
                        )
                    self.refused[usage.resource_id] = now
                    self.summaries.pop((entity.ve_id, pairing.usage.key), None)
                except (GlowmarktConnectionError, GlowmarktRequestError) as err:
                    _LOGGER.debug("Import of %s failed: %s", pairing.usage.label, err)
                    failed = failed or err
                else:
                    if self.refused.pop(usage.resource_id, None) is not None:
                        _LOGGER.info("Glowmarkt is sharing %s data again", pairing.usage.label)
                        self.activity.add(
                            INFO, f"Glowmarkt is sharing {pairing.usage.label} data again."
                        )
                    self._check_stale(entity, pairing)
            self._check_refused(entity)
        await self._check_consents()
        if failed is not None:
            raise failed

    async def _import_pair(
        self,
        entity: VirtualEntity,
        pairing: Pairing,
        usage: Resource,
        cost: Resource | None,
        end: datetime,
    ) -> None:
        tz = dt_util.get_default_time_zone()
        key = pairing.usage.key
        periods = periods_from_options(self.entry.options, key)
        source = self.entry.options.get(OPT_COST_SOURCE, {}).get(key, SOURCE_GLOW)
        fixed = self.fixed.get(key)
        # The cost statistic is keyed on Glowmarkt's cost resource, or on the
        # usage resource when there is none and your tariff prices it.
        cost_resource = cost or (usage if periods or any(f.periods for f in fixed) else None)
        sids = [statistic_id(pairing.usage, usage.resource_id)]
        if cost_resource is not None and pairing.cost is not None:
            sids.append(statistic_id(pairing.cost, cost_resource.resource_id))

        summary = self.summaries.setdefault((entity.ve_id, pairing.usage.key), MeterSummary())
        summary.periods = periods
        since = local_day(end, tz) - timedelta(days=SUMMARY_DAYS - 1)
        # Without a Glowmarkt cost, cost exists only from your tariff's first
        # period: a meter with no usage since then has nothing to price (see
        # _window_start).
        priced_from = (
            local_midnight(datetime.combine(periods[0].start, time(12), tzinfo=tz), tz)
            if periods and cost is None and not fixed
            else None
        )

        start = await self._window_start(sids, usage, end, summary, priced_from)
        recheck_from = self._recheck_window(usage, end)
        if recheck_from is not None and start is not None:
            start = min(start, recheck_from)
        pending = self.reprice.get(entity.ve_id, pairing.usage.key)
        if pending is not None:
            start = await self._reprice_start(entity, pairing, usage, pending, start, tz)
        if start is None or start >= end:
            summary.usage = {}
            summary.complete_days = set()
            if summary.cost is not None:
                summary.cost = {}
            await self._update_meter_reading(entity, pairing, usage, summary)
            return
        start = local_midnight(start, tz).astimezone(start.tzinfo)

        readings = await self.client.get_readings_chunked(
            usage.resource_id, start, end, pause=self.chunk_pause
        )
        self._backfilled.add(sids[0])
        if recheck_from is not None:
            self._rechecked[usage.resource_id] = end
            self.activity.add(
                INFO,
                f"Re-checked {pairing.usage.label} back to {recheck_from.day} {recheck_from:%b} "
                "for readings that arrived late.",
            )
        usage_hours = complete_hours(readings)
        base = await self._write(pairing.usage, usage, entity, usage_hours, start)
        summary.latest = newest_reading_end(readings) or summary.latest
        summary.half_hours = last_day_of_half_hours(readings) or summary.half_hours
        summary.usage = daily_totals(usage_hours, tz, since)
        summary.complete_days = {
            day for day in complete_local_days(usage_hours, tz) if day >= since
        }
        await self._update_meter_reading(entity, pairing, usage, summary, start, base, usage_hours)

        if cost_resource is None or pairing.cost is None:
            if pending == REBUILD and pairing.cost is not None:
                # No cost any more: the old cost history goes.
                await self._clear_statistic(statistic_id(pairing.cost, usage.resource_id))
            if pending is not None:
                await self.reprice.async_clear(entity.ve_id, key)
            return

        glow_hours: dict[datetime, float] = {}
        glow_standing: list[TariffPeriod] = []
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
            # Raises if Glowmarkt can't say, so no day is written without its
            # standing charge; the next poll tries again.
            glow_standing = await self._glow_standing_periods(cost)

        # Days before an "Only from now on" change keep the settings they had.
        total: dict[datetime, float] = {}
        begins = date.min
        for item in [*fixed, None]:
            ends = item.until if item is not None else date.max
            settings = item.options(key) if item is not None else self.entry.options
            total.update(
                price_hours(
                    readings,
                    usage_hours,
                    glow_hours,
                    glow_standing,
                    periods_from_options(settings, key),
                    settings.get(OPT_COST_SOURCE, {}).get(key, SOURCE_GLOW),
                    glow_cost=cost is not None,
                    tz=tz,
                    days=(begins, ends),
                )
            )
            begins = ends
        cost_sid = statistic_id(pairing.cost, cost_resource.resource_id)
        if pending == REBUILD:
            await self._clear_statistic(cost_sid)
        await self._write(pairing.cost, cost_resource, entity, total, start)
        self._backfilled.add(cost_sid)
        if pending is not None:
            await self.reprice.async_clear(entity.ve_id, key)
        summary.cost = daily_totals(total, tz, since)
        summary.glow_standing = glow_standing
        if cost is not None and not periods:
            summary.glow_tariff = await self._glow_current_tariff(cost)

        if cost is not None and periods:
            mine = tariff_cost_hours(readings, usage_hours, periods, tz)
            self._check_cost(entity, pairing, glow_hours, mine, usage_hours, tz, source)
        else:
            # No tariff to compare with any more: nothing can disagree.
            self.cost_checks.pop((entity.ve_id, key), None)
            ir.async_delete_issue(self.hass, DOMAIN, self._cost_issue_id(entity, pairing))

    async def _reprice_start(
        self,
        entity: VirtualEntity,
        pairing: Pairing,
        usage: Resource,
        since: date,
        start: datetime | None,
        tz: tzinfo,
    ) -> datetime | None:
        """Move this poll's window back to the local midnight of ``since``.

        Never earlier than the first reading Glowmarkt holds.
        """
        first = await self.client.get_first_time(usage.resource_id)
        if first is None:  # no data at all, so nothing to price
            await self.reprice.async_clear(entity.ve_id, pairing.usage.key)
            return start
        if since <= local_day(first, tz):
            wanted = floor_hour(first)
        else:
            wanted = datetime.combine(since, time(0), tzinfo=tz).astimezone(UTC)
        return wanted if start is None else min(start, wanted)

    async def _glow_standing_periods(self, cost: Resource) -> list[TariffPeriod]:
        """Glowmarkt's standing charges as tariff periods (standing charge only).

        The earliest one is also used for days before it, because Glowmarkt
        keeps no tariff history from before the account was registered.
        Raises if the request fails and there is no earlier answer to use: an
        empty list means Glowmarkt has no standing charge, not that it failed.
        """
        cached = self._glow_standing.get(cost.resource_id)
        now = dt_util.utcnow()
        if cached and now - cached[0] < GLOW_TARIFF_REFRESH:
            return cached[1]
        try:
            history = await self.client.get_standing_charge_history(cost.resource_id)
        except (GlowmarktConnectionError, GlowmarktRequestError) as err:
            _LOGGER.debug("Could not read Glowmarkt's tariff history: %s", err)
            if cached:
                return cached[1]
            raise
        periods = [
            TariffPeriod(start=date.min if i == 0 else day, standing_charge=pence, unit_rate=0.0)
            for i, (day, pence) in enumerate(history)
        ]
        self._glow_standing[cost.resource_id] = (now, periods)
        return periods

    async def async_meter_reading_changed(self, ve_id: str, meter: str) -> None:
        """A reading was entered: work out the estimate again and tell the sensors."""
        for entity in self.entities:
            if entity.ve_id != ve_id:
                continue
            for pairing in PAIRINGS:
                summary = self.summaries.get((ve_id, pairing.usage.key))
                usage = next(
                    (r for r in entity.resources if r.classifier == pairing.usage_classifier),
                    None,
                )
                if pairing.usage.key == meter and summary is not None and usage is not None:
                    await self._update_meter_reading(entity, pairing, usage, summary)
        async_dispatcher_send(self.hass, signal_updated(self.entry.entry_id))

    async def _update_meter_reading(
        self,
        entity: VirtualEntity,
        pairing: Pairing,
        usage: Resource,
        summary: MeterSummary,
        start: datetime | None = None,
        base: float | None = None,
        usage_hours: dict[datetime, float] | None = None,
    ) -> None:
        """Estimated meter reading: your reading plus the usage since.

        Uses the hours just fetched where it can (the recorder may not have
        written them yet), and the stored statistics for anything older.
        """
        reading = self.meter_readings.get(entity.ve_id, pairing.usage.key)
        if reading is None or pairing.usage.key not in READING_METERS:
            summary.meter_reading = None
            return
        sid = statistic_id(pairing.usage, usage.resource_id)
        hour = reading.hour
        if start is None or base is None or usage_hours is None:
            total_now = await self._sum_before(sid, dt_util.utcnow() + HOUR)
            total_then = await self._sum_before(sid, hour)
        else:
            total_now = base + sum(usage_hours.values())
            if hour >= start:
                total_then = base + sum(v for h, v in usage_hours.items() if h < hour)
            else:
                total_then = await self._sum_before(sid, hour)
        summary.meter_reading = estimate(reading, total_now, total_then)

    async def _glow_current_tariff(self, cost: Resource) -> Tariff | None:
        """The tariff Glowmarkt is applying now (for the unit rate sensor)."""
        cached = self._glow_tariff.get(cost.resource_id)
        now = dt_util.utcnow()
        if cached and now - cached[0] < GLOW_TARIFF_REFRESH:
            return cached[1]
        try:
            tariff = await self.client.get_tariff(cost.resource_id)
        except (GlowmarktConnectionError, GlowmarktRequestError) as err:
            _LOGGER.debug("Could not read Glowmarkt's tariff: %s", err)
            return cached[1] if cached else None
        self._glow_tariff[cost.resource_id] = (now, tariff)
        return tariff

    def _check_stale(self, entity: VirtualEntity, pairing: Pairing) -> None:
        """Raise or clear the "no new data" warning for one meter."""
        summary = self.summaries.get((entity.ve_id, pairing.usage.key))
        issue_id = f"stale_{self.entry.entry_id}_{entity.ve_id}_{pairing.usage.key}"
        key = (entity.ve_id, pairing.usage.key)
        now = dt_util.utcnow()
        if summary is None or summary.latest is None or not summary.is_stale(now):
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            if key in self._quiet:
                self._quiet.discard(key)
                self.activity.add(
                    INFO, f"{pairing.usage.label.capitalize()} data is arriving again."
                )
            return
        latest = dt_util.as_local(summary.latest)
        if key not in self._quiet:
            self._quiet.add(key)
            self.activity.add(
                WARNING,
                f"No new {pairing.usage.label} data since "
                f"{latest:%H:%M} on {latest.day} {latest:%b %Y}.",
            )
        if not summary.is_stale(now, REPAIR_AFTER):
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="stale_data",
            translation_placeholders={
                "meter": pairing.usage.label,
                "property": entity.name or "your property",
                "latest": f"{latest:%H:%M} on {latest.day} {latest:%b %Y}",
            },
        )

    def _check_refused(self, entity: VirtualEntity) -> None:
        """Raise or clear the "Glowmarkt refuses data" warning for a property."""
        issue_id = f"data_refused_{self.entry.entry_id}_{entity.ve_id}"
        if not any(r.resource_id in self.refused for r in entity.resources):
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="data_refused",
            translation_placeholders={"property": entity.name or "your property"},
        )

    async def _check_consents(self) -> None:
        """Once a day, warn when a meter's data consent is about to run out."""
        now = dt_util.utcnow()
        if self._consents_checked and now - self._consents_checked < CONSENT_REFRESH:
            return
        try:
            consents = await self.client.get_consents()
        except GlowmarktError as err:
            _LOGGER.debug("Could not read Glowmarkt's consent status: %s", err)
            return
        self._consents_checked = now
        self.consents = consents
        issue_id = f"consent_expiring_{self.entry.entry_id}"
        ending = sorted(
            consent.valid_until
            for consent in consents
            if consent.verified
            and consent.valid_until is not None
            and now < consent.valid_until <= now + CONSENT_WARNING
        )
        if not ending:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        first = dt_util.as_local(ending[0])
        self.activity.add(
            WARNING,
            f"Glowmarkt's permission to read {len(ending)} meter(s) ends on "
            f"{first.day} {first:%b %Y}. Renew it in the Bright app.",
        )
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="consent_expiring",
            translation_placeholders={
                "day": f"{first.day} {first:%b %Y}",
                "count": str(len(ending)),
            },
        )

    def _cost_issue_id(self, entity: VirtualEntity, pairing: Pairing) -> str:
        return f"cost_mismatch_{self.entry.entry_id}_{entity.ve_id}_{pairing.usage.key}"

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
        self.cost_checks[(entity.ve_id, pairing.usage.key)] = checks
        # Per property, like the other warnings: one property's check must not
        # clear another's warning.
        issue_id = self._cost_issue_id(entity, pairing)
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
        self,
        sids: list[str],
        usage: Resource,
        end: datetime,
        summary: MeterSummary,
        priced_from: datetime | None = None,
    ) -> datetime | None:
        """Where this poll's fetch window begins.

        An empty statistic means a full back-fill, except a cost priced from
        your tariff when the meter has no usage since the tariff's first day:
        there is nothing to price, and without this every restart would fetch
        the whole history again (a gas meter gone quiet before its tariff began).
        """
        last_starts = [await self._last_stat_start(sid) for sid in sids]
        usage_last = last_starts[0]
        nothing_to_price = (
            priced_from is not None and usage_last is not None and usage_last < priced_from
        )
        if any(
            last is None and sid not in self._backfilled and not (i > 0 and nothing_to_price)
            for i, (sid, last) in enumerate(zip(sids, last_starts, strict=True))
        ):
            first = await self.client.get_first_time(usage.resource_id)
            if first is None:
                return None
            _LOGGER.info(
                "Back-filling %s from %s; this can take a few minutes",
                usage.name or usage.classifier,
                first.date(),
            )
            self.activity.add(
                INFO,
                f"Fetching all history for {usage.name or usage.classifier} "
                f"from {first.day} {first:%b %Y}.",
            )
            return floor_hour(first)
        reread_from = floor_hour(end - REREAD)
        stored = [last for last in last_starts if last is not None]
        if not stored:
            return reread_from
        oldest_last = min(stored)
        if oldest_last + HOUR < reread_from:
            # We are more than 7 days behind. Usually that means the meter has
            # stopped sending data (gas since September on one test account), so
            # ask Glowmarkt for its newest reading before re-fetching weeks of
            # empty history every poll.
            newest = await self.client.get_last_time(usage.resource_id)
            if newest is not None:
                summary.latest = newest + HALF_HOUR
            # A new hour needs both halves, so the newest half hour must start
            # later than the first half of the hour after the last one stored.
            if newest is not None and newest <= oldest_last + HOUR:
                return None
        return min(reread_from, oldest_last + HOUR)

    async def _write(
        self,
        series: Series,
        resource: Resource,
        entity: VirtualEntity,
        hours: dict[datetime, float],
        start: datetime,
    ) -> float | None:
        """Write the hours; returns the running total just before ``start``."""
        if not hours:
            return None
        sid = statistic_id(series, resource.resource_id)
        # It has data, so if it is deleted later it gets a full back-fill again.
        self._backfilled.discard(sid)
        base = await self._sum_before(sid, start)
        if self._written.get(sid) == (start, base, hours):
            return base
        self._written[sid] = (start, base, hours)
        # An hour already stored but missing from this answer (Glowmarkt has
        # taken it back, or not sent it this time) keeps its stored value:
        # leaving it out would make every total after it step down.
        stored = await self._states(sid, start, max(hours) + HOUR)
        rows = build_rows({**stored, **hours}, base)
        self._pass_written += len(rows)
        async_add_external_statistics(
            self.hass, metadata(series, resource.resource_id, entity.name), rows
        )
        _LOGGER.debug("Wrote %d hours to %s", len(rows), sid)
        return base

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
            rows = await self._sums(sid, start - lookback, start, "hour")
            if rows:
                return float(rows[-1].get("sum") or 0.0)
        # Silent for over 400 days: look further back by month (one row per
        # month, so this stays small). A month's sum is that of its last hour
        # before the end of the range, and nothing is stored after it.
        rows = await self._sums(sid, _EPOCH, start - timedelta(days=400), "month")
        if rows:
            return float(rows[-1].get("sum") or 0.0)
        return 0.0

    async def _states(self, sid: str, begin: datetime, end: datetime) -> dict[datetime, float]:
        """Stored hourly values for ``sid`` that start in ``[begin, end)``."""
        result = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            begin,
            end,
            {sid},
            "hour",
            None,
            {"state"},
        )
        states: dict[datetime, float] = {}
        for row in result.get(sid, []):
            hour = dt_util.utc_from_timestamp(row["start"])
            value = row.get("state")
            if hour < end and value is not None:
                states[hour] = float(value)
        return states

    async def _sums(
        self, sid: str, begin: datetime, end: datetime, period: Literal["hour", "month"]
    ) -> list[Mapping[str, Any]]:
        """Stored ``sum`` rows for ``sid`` that start in ``[begin, end)``."""
        result = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            begin,
            end,
            {sid},
            period,
            None,
            {"sum"},
        )
        return [
            row for row in result.get(sid, []) if dt_util.utc_from_timestamp(row["start"]) < end
        ]
