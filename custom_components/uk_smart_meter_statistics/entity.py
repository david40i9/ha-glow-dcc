"""Shared base for UK Smart Meter Statistics sensors: one meter of one property."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .api import Resource, VirtualEntity
from .const import DOMAIN
from .statistics import MeterSummary, Pairing, signal_updated

if TYPE_CHECKING:
    from . import GlowConfigEntry

# Meter names used in entity names, e.g. "Electricity import today".
METER_NAMES = {
    "electricity_import": "Electricity import",
    "electricity_export": "Electricity export",
    "gas": "Gas",
}


class GlowMeterEntity(Entity):
    """An entity that shows something the importer worked out for one meter.

    It is updated when an import pass finishes, not polled.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        entry: GlowConfigEntry,
        entity: VirtualEntity,
        pairing: Pairing,
        usage: Resource,
        kind: str,
    ) -> None:
        self._entry = entry
        self._ve = entity
        self._pairing = pairing
        self._usage = usage
        self._attr_translation_key = kind
        self._attr_translation_placeholders = {"meter": METER_NAMES[pairing.usage.key]}
        self._attr_unique_id = f"{entity.ve_id}_{pairing.usage.key}_{kind}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entity.ve_id)})

    @property
    def summary(self) -> MeterSummary | None:
        return self._entry.runtime_data.importer.summaries.get(
            (self._ve.ve_id, self._pairing.usage.key)
        )

    @property
    def available(self) -> bool:
        importer = self._entry.runtime_data.importer
        return self.summary is not None and self._usage.resource_id not in importer.refused

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_updated(self._entry.entry_id), self._handle_update
            )
        )

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()
