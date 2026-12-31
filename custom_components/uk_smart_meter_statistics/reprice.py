"""Cost history waiting to be priced again.

When you change your tariff, only the days from the first one it affects are
priced again, and earlier days are kept. The date is kept in Home Assistant's
storage until the next import has done it, so a restart in between doesn't
forget it.

"Only from now on" keeps the earlier settings for the days before the change
(``FixedPricesStore``), so they go on pricing those days exactly as before.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .tariff import OPT_COST_SOURCE, OPT_TARIFFS, SOURCE_GLOW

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


# The day a rebuild is waiting for: the meter's cost history is cleared and
# built again on its next successful import, not before, so a meter Glowmarkt
# refuses (or a failed request) never loses the costs it has.
REBUILD = date.min


@dataclass(frozen=True, slots=True)
class FixedPrices:
    """Days before ``until`` keep the prices of these settings ("Only from now on").

    ``periods`` are the tariff periods as stored in the options, and
    ``source`` the cost source, as they were when the choice was made.
    """

    until: date
    periods: list[dict[str, Any]]
    source: str

    def options(self, meter: str) -> dict[str, Any]:
        """These settings in the shape of the config entry options."""
        return {OPT_TARIFFS: {meter: self.periods}, OPT_COST_SOURCE: {meter: self.source}}


class FixedPricesStore:
    """For each meter, the earlier settings that still price days already gone.

    Choosing "Only from now on" for a tariff change adds one: days before
    today stay priced as they were, even when a late reading for one of them
    arrives later. Pricing from a day (or rebuilding) takes back the ones it
    replaces.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, list[dict[str, Any]]]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.fixed_prices"
        )
        self._fixed: dict[str, list[FixedPrices]] = {}

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self._fixed = {}
        for meter, items in data.items():
            try:
                self._fixed[meter] = sorted(
                    (
                        FixedPrices(
                            until=date.fromisoformat(item["until"]),
                            periods=list(item["periods"]),
                            source=str(item["source"]),
                        )
                        for item in items
                    ),
                    key=lambda fixed: fixed.until,
                )
            except (KeyError, TypeError, ValueError):
                continue

    def get(self, meter: str) -> list[FixedPrices]:
        """Oldest first: each covers the days from the one before's ``until``."""
        return list(self._fixed.get(meter, []))

    async def async_fix(self, meter: str, until: date, old: Mapping[str, Any]) -> None:
        """Keep days before ``until`` priced by the settings in ``old``."""
        fixed = self._fixed.setdefault(meter, [])
        if fixed and fixed[-1].until >= until:
            return  # already fixed up to then, by settings that were older still
        fixed.append(
            FixedPrices(
                until=until,
                periods=list(old.get(OPT_TARIFFS, {}).get(meter, [])),
                source=str(old.get(OPT_COST_SOURCE, {}).get(meter, SOURCE_GLOW)),
            )
        )
        await self._save()

    async def async_release(self, meter: str, since: date) -> None:
        """Days from ``since`` on follow the current settings again."""
        fixed = self._fixed.get(meter, [])
        kept: list[FixedPrices] = []
        for item in fixed:
            begins = kept[-1].until if kept else date.min
            if item.until <= since:
                kept.append(item)
            elif begins < since:
                kept.append(FixedPrices(since, item.periods, item.source))
        if kept != fixed:
            if kept:
                self._fixed[meter] = kept
            else:
                self._fixed.pop(meter, None)
            await self._save()

    async def _save(self) -> None:
        await self._store.async_save(
            {
                meter: [
                    {"until": f.until.isoformat(), "periods": f.periods, "source": f.source}
                    for f in items
                ]
                for meter, items in self._fixed.items()
            }
        )

    async def async_remove(self) -> None:
        await self._store.async_remove()
