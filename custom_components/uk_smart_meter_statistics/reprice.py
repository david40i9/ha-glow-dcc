"""Cost history waiting to be priced again.

When you change your tariff, only the days from the first one it affects are
priced again, and earlier days are kept. The date is kept in Home Assistant's
storage until the next import has done it, so a restart in between doesn't
forget it.
"""

from __future__ import annotations

from datetime import date

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORAGE_VERSION = 1


class RepriceStore:
    """The day each property's meter must be priced again from, if any."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, str]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.reprice"
        )
        self._since: dict[str, date] = {}

    @staticmethod
    def key(ve_id: str, meter: str) -> str:
        return f"{ve_id}_{meter}"

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self._since = {}
        for key, text in data.items():
            try:
                self._since[key] = date.fromisoformat(text)
            except (TypeError, ValueError):
                continue

    def get(self, ve_id: str, meter: str) -> date | None:
        return self._since.get(self.key(ve_id, meter))

    async def async_set_earliest(self, ve_id: str, meter: str, day: date) -> None:
        """Price again from ``day``, or from an earlier day if one is already waiting."""
        key = self.key(ve_id, meter)
        current = self._since.get(key)
        self._since[key] = day if current is None else min(current, day)
        await self._save()

    async def async_clear(self, ve_id: str, meter: str) -> None:
        if self._since.pop(self.key(ve_id, meter), None) is not None:
            await self._save()

    async def _save(self) -> None:
        await self._store.async_save({key: day.isoformat() for key, day in self._since.items()})

    async def async_remove(self) -> None:
        await self._store.async_remove()
