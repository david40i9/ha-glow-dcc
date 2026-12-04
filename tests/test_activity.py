"""The activity log shown on the Smart meter page."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from homeassistant.core import HomeAssistant

from custom_components.uk_smart_meter_statistics.activity import (
    INFO,
    MAX_ENTRIES,
    WARNING,
    ActivityLog,
)

T0 = datetime(2026, 12, 4, 17, 7, tzinfo=UTC)


async def test_a_repeat_bumps_the_count_instead_of_a_new_line(hass: HomeAssistant) -> None:
    log = ActivityLog(hass, "entry")
    log.add(INFO, "Checked Glowmarkt: nothing new.", T0)
    log.add(INFO, "Checked Glowmarkt: nothing new.", T0 + timedelta(minutes=30))
    log.add(WARNING, "Couldn't get data from Glowmarkt.", T0 + timedelta(hours=1))
    log.add(INFO, "Checked Glowmarkt: nothing new.", T0 + timedelta(hours=2))

    entries = log.newest_first()
    assert [e["message"] for e in entries] == [
        "Checked Glowmarkt: nothing new.",
        "Couldn't get data from Glowmarkt.",
        "Checked Glowmarkt: nothing new.",
    ]
    oldest = entries[-1]
    assert oldest["count"] == 2
    assert oldest["when"] == T0.isoformat()
    assert oldest["last"] == (T0 + timedelta(minutes=30)).isoformat()


async def test_the_log_is_kept_short(hass: HomeAssistant) -> None:
    log = ActivityLog(hass, "entry")
    for i in range(MAX_ENTRIES + 5):
        log.add(INFO, f"Event {i}", T0 + timedelta(minutes=i))
    entries = log.newest_first()
    assert len(entries) == MAX_ENTRIES
    assert entries[0]["message"] == f"Event {MAX_ENTRIES + 4}"


async def test_the_log_survives_a_restart(hass: HomeAssistant, hass_storage: dict) -> None:
    hass_storage["uk_smart_meter_statistics.entry.activity"] = {
        "version": 1,
        "key": "uk_smart_meter_statistics.entry.activity",
        "data": [
            {
                "when": T0.isoformat(),
                "level": "warning",
                "message": "Saved",
                "count": 3,
                "last": (T0 + timedelta(hours=1)).isoformat(),
            },
            {"when": "not a date", "level": "info", "message": "Broken entry is skipped"},
        ],
    }
    log = ActivityLog(hass, "entry")
    await log.async_load()
    entries = log.newest_first()
    assert len(entries) == 1
    assert entries[0]["message"] == "Saved"
    assert entries[0]["count"] == 3
