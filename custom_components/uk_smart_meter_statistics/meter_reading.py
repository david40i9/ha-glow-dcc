"""Estimated meter reading: a reading you enter, plus the usage since.

Glowmarkt has no meter register reading for DCC meters (its
``cumulative-readings`` call is not implemented for them), so the reading
shown is an estimate: the reading you took from the meter, plus the
half-hourly usage Glowmarkt has reported since then. It drifts if
half hours are missing, so enter a new reading now and then.

The reading is matched to the nearest hour, because usage is stored by the
hour. Readings are kept in Home Assistant's storage, not in the integration's
options, so entering one doesn't rebuild the cost history.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

STORAGE_VERSION = 1
# Meters with a reading on the meter in kWh. Gas meters read in cubic
# metres, which needs the calorific value to convert, so gas is left out.
READING_METERS = ("electricity_import", "electricity_export")


@dataclass(frozen=True, slots=True)
class MeterReading:
    """A reading taken from the meter."""

    reading: float  # kWh
    taken_at: datetime  # UTC

    @property
    def hour(self) -> datetime:
        """The hour boundary the reading is matched to (nearest hour, UTC)."""
        rounded = self.taken_at + timedelta(minutes=30)
        return rounded.replace(minute=0, second=0, microsecond=0)


def estimate(reading: MeterReading, total_now: float, total_at_reading: float) -> float:
    """The reading plus usage since. Never below the reading itself."""
    return reading.reading + max(0.0, total_now - total_at_reading)


class MeterReadingStore:
    """The readings entered for one Bright account, by property and meter."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, dict[str, Any]]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.meter_readings"
        )
        self._readings: dict[str, MeterReading] = {}

    @staticmethod
    def key(ve_id: str, meter: str) -> str:
        return f"{ve_id}_{meter}"

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self._readings = {}
        for key, item in data.items():
            taken_at = dt_util.parse_datetime(str(item.get("taken_at", "")))
            if taken_at is not None and isinstance(item.get("reading"), int | float):
                self._readings[key] = MeterReading(float(item["reading"]), taken_at)

    def get(self, ve_id: str, meter: str) -> MeterReading | None:
        return self._readings.get(self.key(ve_id, meter))

    async def async_set(self, ve_id: str, meter: str, reading: MeterReading) -> None:
        self._readings[self.key(ve_id, meter)] = reading
        await self._store.async_save(
            {
                key: {"reading": item.reading, "taken_at": item.taken_at.isoformat()}
                for key, item in self._readings.items()
            }
        )

    async def async_remove(self) -> None:
        await self._store.async_remove()
