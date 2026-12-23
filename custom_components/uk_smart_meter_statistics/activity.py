"""A short, plain-English log of what the integration did, for the Smart meter page.

Each entry is one thing a user would want to know: data arrived, Glowmarkt
couldn't be reached, a meter's data was refused, consent is running out. The
same message straight after itself is not added again: the entry counts the
repeats and remembers when the last one was, so a half-hourly "nothing new"
stays one line. Kept in Home Assistant's storage so it survives a restart.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

STORAGE_VERSION = 1
MAX_ENTRIES = 200
SAVE_DELAY = 30  # seconds: a burst of entries is written once
INFO = "info"
WARNING = "warning"
ERROR = "error"


@dataclass(slots=True)
class Entry:
    """One line of the log."""

    when: datetime  # first time it happened
    level: str
    message: str
    count: int = 1
    last: datetime | None = None  # latest repeat, when count > 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "when": self.when.isoformat(),
            "level": self.level,
            "message": self.message,
            "count": self.count,
            "last": self.last.isoformat() if self.last else None,
        }


class ActivityLog:
    """The log for one Bright account, newest last in memory."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[list[dict[str, Any]]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.activity"
        )
        self._entries: deque[Entry] = deque(maxlen=MAX_ENTRIES)

    async def async_load(self) -> None:
        for item in await self._store.async_load() or []:
            when = dt_util.parse_datetime(str(item.get("when", "")))
            if when is None or not isinstance(item.get("message"), str):
                continue
            last = dt_util.parse_datetime(str(item.get("last") or ""))
            self._entries.append(
                Entry(
                    when=when,
                    level=str(item.get("level", INFO)),
                    message=item["message"],
                    count=int(item.get("count", 1) or 1),
                    last=last,
                )
            )

    @callback
    def add(self, level: str, message: str, when: datetime | None = None) -> None:
        """Record something; a repeat of the latest entry only bumps its count."""
        now = when or dt_util.utcnow()
        latest = self._entries[-1] if self._entries else None
        if latest is not None and latest.message == message and latest.level == level:
            latest.count += 1
            latest.last = now
        else:
            self._entries.append(Entry(when=now, level=level, message=message))
        self._store.async_delay_save(self._data, SAVE_DELAY)

    async def async_save_now(self) -> None:
        """Write the log without waiting, before something reads it back."""
        await self._store.async_save(self._data())

    def _data(self) -> list[dict[str, Any]]:
        return [entry.as_dict() for entry in self._entries]

    def newest_first(self) -> list[dict[str, Any]]:
        """The log for the page, newest entry first."""
        return [entry.as_dict() for entry in reversed(self._entries)]

    async def async_remove(self) -> None:
        await self._store.async_remove()
