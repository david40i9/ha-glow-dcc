"""Glow DCC: smart meter data from the Hildebrand Glowmarkt (Bright) API.

The domain is ``ha_glow_dcc`` so it can be installed next to the existing
``hildebrandglow_dcc`` integration without either one touching the other.

It logs in, finds your meters, shows one device per property and imports
half-hourly usage and cost as long-term statistics for the Energy dashboard
(see ``statistics.py``). Sensors show today and yesterday, the rates and
whether data has stopped arriving; warnings go to Settings → Repairs.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime

import probatio as vol
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import service
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.recorder import get_instance
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .api import GlowmarktAuthError, GlowmarktClient, GlowmarktError, VirtualEntity
from .const import DOMAIN, SUPPORTED_CLASSIFIERS
from .meter_reading import MeterReadingStore
from .statistics import StatisticsImporter
from .tariff import changes_the_past

# Ask Glowmarkt to fetch new readings on each half hour, then poll a few
# minutes later, when they are most likely to have arrived.
CATCHUP_MINUTES = (0, 30)
POLL_MINUTES = (7, 37)
PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]
SERVICE_SET_METER_READING = "set_meter_reading"
ATTR_READING = "reading"
ATTR_TAKEN_AT = "taken_at"

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

__all__ = ["DOMAIN"]


@dataclass(slots=True)
class GlowRuntimeData:
    """What a loaded config entry keeps in memory."""

    client: GlowmarktClient
    virtual_entities: list[VirtualEntity]
    importer: StatisticsImporter
    meter_readings: MeterReadingStore


type GlowConfigEntry = ConfigEntry[GlowRuntimeData]


def supported(entities: list[VirtualEntity]) -> list[VirtualEntity]:
    """Only the properties that have electricity or gas data we understand."""
    return [
        entity
        for entity in entities
        if any(r.classifier in SUPPORTED_CLASSIFIERS for r in entity.resources)
    ]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the "set meter reading" action (used on the meter reading sensor)."""
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_SET_METER_READING,
        entity_domain=SENSOR_DOMAIN,
        schema={
            vol.Required(ATTR_READING): vol.All(vol.Coerce(float), vol.Range(min=0)),
            vol.Optional(ATTR_TAKEN_AT): cv.datetime,
        },
        func="async_set_meter_reading",
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GlowConfigEntry) -> bool:
    """Log in, find the meters and register a device for each property."""
    client = GlowmarktClient(
        async_get_clientsession(hass),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    try:
        entities = supported(await client.get_virtual_entities())
    except GlowmarktAuthError as err:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="invalid_auth"
        ) from err
    except GlowmarktError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="cannot_connect"
        ) from err

    meter_readings = MeterReadingStore(hass, entry.entry_id)
    await meter_readings.async_load()
    importer = StatisticsImporter(hass, entry, client, entities, meter_readings)
    entry.runtime_data = GlowRuntimeData(
        client=client,
        virtual_entities=entities,
        importer=importer,
        meter_readings=meter_readings,
    )

    device_registry = dr.async_get(hass)
    for entity in entities:
        device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, entity.ve_id)},
            name=entity.name or "Glow DCC",
            manufacturer="Hildebrand Glowmarkt",
            model="DCC smart meter data",
            entry_type=dr.DeviceEntryType.SERVICE,
        )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # First import (and back-fill, on a new install) runs in the background so
    # Home Assistant start-up isn't held up. It is cancelled on unload.
    entry.async_create_background_task(hass, importer.async_update(), f"{DOMAIN} first import")
    entry.async_on_unload(
        async_track_time_change(hass, importer.async_update, minute=list(POLL_MINUTES), second=0)
    )

    @callback
    def _catchup(_now: datetime) -> None:
        # A background task, so it is cancelled if the entry unloads mid-wait.
        entry.async_create_background_task(hass, importer.async_catchup(), f"{DOMAIN} catch-up")

    entry.async_on_unload(
        async_track_time_change(hass, _catchup, minute=list(CATCHUP_MINUTES), second=0)
    )
    # Only a change to the options (tariff, cost source) reloads the entry. A
    # new password (re-login) changes the entry's data, which also fires the
    # update listeners, and must leave the cost history alone.
    options_now = dict(entry.options)

    async def _on_entry_updated(hass: HomeAssistant, entry: GlowConfigEntry) -> None:
        if dict(entry.options) == options_now:
            return
        today = dt_util.now().date()
        await _async_options_updated(
            hass, entry, changes_the_past(options_now, entry.options, today)
        )

    entry.async_on_unload(entry.add_update_listener(_on_entry_updated))
    return True


async def _async_options_updated(
    hass: HomeAssistant, entry: GlowConfigEntry, reprice_history: bool
) -> None:
    """Tariff or cost source changed: reprice the cost history if needed, then reload.

    When the change could alter how past days are priced, the cost statistics
    are cleared so the next import back-fills them, priced with the new
    settings, from the first reading Glowmarkt holds. A price change that
    starts in the future leaves them alone.
    """
    cost_ids = entry.runtime_data.importer.cost_statistic_ids() if reprice_history else []
    if cost_ids:
        done: asyncio.Future[None] = hass.loop.create_future()

        def _on_done() -> None:  # called from the recorder thread
            hass.loop.call_soon_threadsafe(done.set_result, None)

        get_instance(hass).async_clear_statistics(cost_ids, on_done=_on_done)
        await done
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: GlowConfigEntry) -> bool:
    """Remove the sensors; the import timer is stopped by ``async_on_unload``."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: GlowConfigEntry) -> None:
    """Clear this account's warnings and saved meter readings when it is deleted."""
    await MeterReadingStore(hass, entry.entry_id).async_remove()
    registry = ir.async_get(hass)
    for domain, issue_id in list(registry.issues):
        if domain == DOMAIN and entry.entry_id in issue_id:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
