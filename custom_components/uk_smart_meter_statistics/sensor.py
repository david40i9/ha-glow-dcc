"""Sensors: usage and cost today and yesterday, rates, and newest data.

These are for looking at, not for the Energy dashboard. Smart meter data
arrives hours late, so "today" is "today so far, as far as Glowmarkt has
it". The Energy dashboard should use the hourly statistics instead (see
``statistics.py``). That is why none of these has a state class.

The estimated meter reading needs a reading from you first: use the
"Set meter reading" action on it (see ``meter_reading.py``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory, UnitOfEnergy
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .api import Resource, VirtualEntity
from .const import DOMAIN
from .entity import GlowMeterEntity
from .meter_reading import READING_METERS, MeterReading
from .statistics import CURRENCY, PAIRINGS, MeterSummary, Pairing
from .tariff import periods_from_options

if TYPE_CHECKING:
    from . import GlowConfigEntry

# Entities only change when an import pass finishes.
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class GlowSensorDescription(SensorEntityDescription):
    """How to work out one sensor's value from a meter summary."""

    value: Callable[[MeterSummary, datetime], float | datetime | None]
    needs_cost: bool = False
    # Rates change on the half hour and "today" changes at midnight, so
    # re-check those then, not only when an import finishes.
    half_hourly: bool = False


def _today(now: datetime) -> date:
    return dt_util.as_local(now).date()


def _day_total(
    days: dict[date, float] | None, day: date, summary: MeterSummary, now: datetime
) -> float | None:
    """A day's total. Nothing in yet counts as 0, unless the meter has gone quiet."""
    if days is None:
        return None
    if day in days:
        return days[day]
    return None if summary.is_stale(now) is not False else 0.0


def _pounds(pence: float | None) -> float | None:
    return None if pence is None else pence / 100


SENSORS: tuple[GlowSensorDescription, ...] = (
    GlowSensorDescription(
        key="usage_today",
        half_hourly=True,
        translation_key="usage_today",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value=lambda s, now: _day_total(s.usage, _today(now), s, now),
    ),
    GlowSensorDescription(
        key="usage_yesterday",
        half_hourly=True,
        translation_key="usage_yesterday",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value=lambda s, now: _day_total(s.usage, _today(now) - timedelta(days=1), s, now),
    ),
    GlowSensorDescription(
        key="cost_today",
        half_hourly=True,
        translation_key="cost_today",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY,
        suggested_display_precision=2,
        needs_cost=True,
        value=lambda s, now: _day_total(s.cost, _today(now), s, now),
    ),
    GlowSensorDescription(
        key="cost_yesterday",
        half_hourly=True,
        translation_key="cost_yesterday",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY,
        suggested_display_precision=2,
        needs_cost=True,
        value=lambda s, now: _day_total(s.cost, _today(now) - timedelta(days=1), s, now),
    ),
    GlowSensorDescription(
        key="unit_rate",
        translation_key="unit_rate",
        native_unit_of_measurement=f"{CURRENCY}/{UnitOfEnergy.KILO_WATT_HOUR}",
        suggested_display_precision=4,
        needs_cost=True,
        half_hourly=True,
        value=lambda s, now: _pounds(s.unit_rate(now, dt_util.get_default_time_zone())),
    ),
    GlowSensorDescription(
        key="standing_charge",
        translation_key="standing_charge",
        native_unit_of_measurement=f"{CURRENCY}/d",
        suggested_display_precision=4,
        needs_cost=True,
        value=lambda s, now: _pounds(s.standing_charge(now, dt_util.get_default_time_zone())),
    ),
    GlowSensorDescription(
        key="last_half_hour",
        translation_key="last_half_hour",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=3,
        value=lambda s, _now: s.half_hours[-1].value if s.half_hours else None,
    ),
    GlowSensorDescription(
        key="latest_data",
        translation_key="latest_data",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s, _now: s.latest,
    ),
)


def has_cost(entry: GlowConfigEntry, pairing: Pairing, resources: dict[str, Resource]) -> bool:
    """Whether a cost is worked out for this meter (Glowmarkt's or your tariff's)."""
    if pairing.cost is None:
        return False
    if pairing.cost_classifier in resources:
        return True
    return bool(periods_from_options(entry.options, pairing.usage.key))


def meters(entities: list[VirtualEntity]) -> list[tuple[VirtualEntity, Pairing, Resource]]:
    """Every (property, meter, usage resource) the account has."""
    found = []
    for entity in entities:
        by_classifier = {r.classifier: r for r in entity.resources}
        for pairing in PAIRINGS:
            usage = by_classifier.get(pairing.usage_classifier)
            if usage is not None:
                found.append((entity, pairing, usage))
    return found


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GlowConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """One set of sensors per meter per property."""
    sensors: list[GlowSensor] = []
    for entity, pairing, usage in meters(entry.runtime_data.virtual_entities):
        resources = {r.classifier: r for r in entity.resources}
        cost = has_cost(entry, pairing, resources)
        sensors.extend(
            SENSOR_CLASSES.get(description.key, GlowSensor)(
                entry, entity, pairing, usage, description
            )
            for description in SENSORS
            if cost or not description.needs_cost
        )
        if pairing.usage.key in READING_METERS:
            sensors.append(GlowMeterReadingSensor(entry, entity, pairing, usage, METER_READING))
    async_add_entities(sensors)


class GlowSensor(GlowMeterEntity, SensorEntity):
    """One value for one meter."""

    entity_description: GlowSensorDescription

    def __init__(
        self,
        entry: GlowConfigEntry,
        entity: VirtualEntity,
        pairing: Pairing,
        usage: Resource,
        description: GlowSensorDescription,
    ) -> None:
        super().__init__(entry, entity, pairing, usage, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | datetime | None:
        summary = self.summary
        if summary is None:
            return None
        return self.entity_description.value(summary, dt_util.utcnow())

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.entity_description.half_hourly:
            self.async_on_remove(
                async_track_time_change(self.hass, self._handle_time, minute=[0, 30], second=1)
            )

    @callback
    def _handle_time(self, _now: datetime) -> None:
        self.async_write_ha_state()

    async def async_set_meter_reading(
        self, reading: float, taken_at: datetime | None = None, **_: Any
    ) -> None:
        """Only the meter reading sensor takes a reading."""
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_a_meter_reading_sensor"
        )


METER_READING = GlowSensorDescription(
    key="meter_reading",
    translation_key="meter_reading",
    device_class=SensorDeviceClass.ENERGY,
    native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    suggested_display_precision=1,
    value=lambda s, _now: s.meter_reading,
)


class GlowMeterReadingSensor(GlowSensor):
    """Estimated meter reading: the reading you entered plus usage since."""

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        reading = self._entry.runtime_data.meter_readings.get(
            self._ve.ve_id, self._pairing.usage.key
        )
        if reading is None:
            return None
        return {
            "reading_entered": reading.reading,
            "reading_taken_at": reading.taken_at.isoformat(),
            "estimated": True,
        }

    async def async_set_meter_reading(
        self, reading: float, taken_at: datetime | None = None, **_: Any
    ) -> None:
        """Save a reading taken from the meter (now, unless a time is given)."""
        now = dt_util.utcnow()
        if taken_at is None:
            taken_at = now
        elif taken_at.tzinfo is None:
            taken_at = taken_at.replace(tzinfo=dt_util.get_default_time_zone())
        taken_at = dt_util.as_utc(taken_at)
        if taken_at > now + timedelta(minutes=5):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="reading_in_future"
            )
        data = self._entry.runtime_data
        await data.meter_readings.async_set(
            self._ve.ve_id, self._pairing.usage.key, MeterReading(reading, taken_at)
        )
        await data.importer.async_meter_reading_changed(self._ve.ve_id, self._pairing.usage.key)


class GlowHalfHourSensor(GlowSensor):
    """The newest half hour's usage, with the last 24 hours as an attribute.

    The ``readings`` attribute is for chart cards (for example ApexCharts):
    a list of ``{"start": <local ISO time>, "kwh": <value or null>}``. It is
    left out of the recorder so it doesn't fill the database.
    """

    _unrecorded_attributes = frozenset({"readings", "start"})

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        summary = self.summary
        if summary is None or not summary.half_hours:
            return None
        return {
            "start": dt_util.as_local(summary.half_hours[-1].start).isoformat(),
            "readings": [
                {
                    "start": dt_util.as_local(r.start).isoformat(),
                    "kwh": None if r.value is None else round(r.value, 3),
                }
                for r in summary.half_hours
            ],
        }


class GlowLatestSensor(GlowSensor):
    """When the newest data ended, and whether anything before it is missing.

    Data arrives in batches and not always in order, so the newest half hour
    can be in while earlier ones are still to come. The attributes say how
    many of the 24 hours before it are missing and where the first gap is.
    """

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        summary = self.summary
        if summary is None or not summary.half_hours:
            return None
        missing = summary.missing_half_hours
        return {
            "missing_half_hours": len(missing),
            "first_missing": dt_util.as_local(missing[0]).isoformat() if missing else None,
        }


class GlowDaySensor(GlowSensor):
    """A day's usage or cost, saying whether every hour of the day is in.

    Smart meter data arrives a day or more late, so "yesterday" is often
    still a part day. ``complete`` is false until all of its hours have
    arrived; anything that needs the final figure should wait for it.
    """

    _day_offset = 0

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        summary = self.summary
        if summary is None:
            return None
        day = _today(dt_util.utcnow()) - timedelta(days=self._day_offset)
        return {"complete": day in summary.complete_days}


class GlowYesterdaySensor(GlowDaySensor):
    """Yesterday's usage or cost."""

    _day_offset = 1


SENSOR_CLASSES: dict[str, type[GlowSensor]] = {
    "usage_today": GlowDaySensor,
    "cost_today": GlowDaySensor,
    "usage_yesterday": GlowYesterdaySensor,
    "cost_yesterday": GlowYesterdaySensor,
    "last_half_hour": GlowHalfHourSensor,
    "latest_data": GlowLatestSensor,
}
