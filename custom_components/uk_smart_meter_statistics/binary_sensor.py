"""Binary sensor: "no new data" for each meter.

On when the newest reading Glowmarkt holds is more than a day old. DCC data
is often a few hours late, so a day is well past normal lateness. A warning
also appears in Settings → Repairs.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import Resource, VirtualEntity
from .entity import GlowMeterEntity
from .sensor import meters
from .statistics import Pairing

if TYPE_CHECKING:
    from . import GlowConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GlowConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """One "no new data" sensor per meter per property."""
    async_add_entities(
        GlowStaleSensor(entry, entity, pairing, usage)
        for entity, pairing, usage in meters(entry.runtime_data.virtual_entities)
    )


class GlowStaleSensor(GlowMeterEntity, BinarySensorEntity):
    """On when a meter's data has stopped arriving."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, entry: GlowConfigEntry, entity: VirtualEntity, pairing: Pairing, usage: Resource
    ) -> None:
        super().__init__(entry, entity, pairing, usage, "stale_data")

    @property
    def is_on(self) -> bool | None:
        summary = self.summary
        return None if summary is None else summary.is_stale(dt_util.utcnow())
