"""UK Smart Meter Statistics: smart meter data from the Hildebrand Glowmarkt (Bright) API.

The domain is ``uk_smart_meter_statistics`` so it can be installed next to the existing
``hildebrandglow_dcc`` integration without either one touching the other.

It logs in, finds your meters, shows one device per property and imports
half-hourly usage and cost as long-term statistics for the Energy dashboard
(see ``statistics.py``). Sensors show today and yesterday, the rates and
whether data has stopped arriving; warnings go to Settings → Repairs.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import probatio as vol
from homeassistant.components import persistent_notification, websocket_api
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import service
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.typing import ConfigType

from .activity import INFO, ActivityLog
from .api import GlowmarktAuthError, GlowmarktClient, GlowmarktError, VirtualEntity
from .const import (
    CATCHUP_MINUTES,
    DATA_ADD_ENERGY,
    DATA_WELCOME,
    DOMAIN,
    OPT_IGNORED,
    OPT_RECHECK_DAYS,
    POLL_MINUTES,
    SUPPORTED_CLASSIFIERS,
    device_name,
)
from .energy import ADDED, ALREADY_SET_UP, UNAVAILABLE, async_add_to_energy_dashboard
from .meter_reading import MeterReadingStore
from .panel import (
    async_hide_panel_unless_wanted,
    async_show_panel,
    restarting,
    shows_panel,
    ws_panel_layout,
    ws_panel_status,
)
from .reprice import FixedPricesStore, RepriceStore
from .settings import async_register_commands
from .statistics import StatisticsImporter

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]
SERVICE_SET_METER_READING = "set_meter_reading"
SERVICE_RECHECK_GAPS = "recheck_gaps"
ATTR_READING = "reading"
ATTR_TAKEN_AT = "taken_at"

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

__all__ = ["DOMAIN"]


@dataclass(slots=True)
class GlowRuntimeData:
    """What a loaded config entry keeps in memory."""

    client: GlowmarktClient
    virtual_entities: list[VirtualEntity]
    all_virtual_entities: list[VirtualEntity]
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
    """Register the actions: set meter reading, and re-check older gaps now."""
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

    async def _recheck_gaps(call: ServiceCall) -> None:
        entries = [
            entry
            for entry in hass.config_entries.async_loaded_entries(DOMAIN)
            if int(entry.options.get(OPT_RECHECK_DAYS, 0) or 0) > 0
        ]
        if not entries:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="recheck_off")
        worked = [await entry.runtime_data.importer.async_recheck_now() for entry in entries]
        if not all(worked):
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="recheck_failed")

    hass.services.async_register(DOMAIN, SERVICE_RECHECK_GAPS, _recheck_gaps)
    websocket_api.async_register_command(hass, ws_panel_layout)
    websocket_api.async_register_command(hass, ws_panel_status)
    async_register_commands(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GlowConfigEntry) -> bool:
    """Log in, find the meters and register a device for each property."""
    client = GlowmarktClient(
        async_get_clientsession(hass),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    try:
        all_entities = supported(await client.get_virtual_entities())
    except GlowmarktAuthError as err:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="invalid_auth"
        ) from err
    except GlowmarktError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="cannot_connect"
        ) from err

    ignored = set(entry.options.get(OPT_IGNORED, []))
    entities = [e for e in all_entities if e.ve_id not in ignored]

    meter_readings = MeterReadingStore(hass, entry.entry_id)
    await meter_readings.async_load()
    reprice = RepriceStore(hass, entry.entry_id)
    await reprice.async_load()
    fixed = FixedPricesStore(hass, entry.entry_id)
    await fixed.async_load()
    activity = ActivityLog(hass, entry.entry_id)
    await activity.async_load()
    activity.add(INFO, "Started: signed in to Bright and found your meters.")
    importer = StatisticsImporter(
        hass, entry, client, entities, meter_readings, reprice, activity, fixed=fixed
    )
    entry.runtime_data = GlowRuntimeData(
        client=client,
        virtual_entities=entities,
        all_virtual_entities=all_entities,
        importer=importer,
        meter_readings=meter_readings,
    )

    device_registry = dr.async_get(hass)
    _remove_ignored(hass, entry, device_registry, ignored)
    for entity in entities:
        device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, entity.ve_id)},
            name=device_name(entity.name),
            manufacturer="Hildebrand Glowmarkt",
            model="DCC smart meter data",
            entry_type=dr.DeviceEntryType.SERVICE,
        )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if shows_panel(entry):
        await async_show_panel(hass)

    if entry.data.get(DATA_WELCOME):
        _show_welcome(hass, entry)

    # First import (and back-fill, on a new install) runs in the background so
    # Home Assistant start-up isn't held up. It is cancelled on unload.
    entry.async_create_background_task(
        hass, _first_import(hass, entry, importer, entities), f"{DOMAIN} first import"
    )

    @callback
    def _poll(_now: datetime) -> None:
        # A background task, so a reload or unload stops an import that is running.
        entry.async_create_background_task(hass, importer.async_update(), f"{DOMAIN} import")

    entry.async_on_unload(async_track_time_change(hass, _poll, minute=list(POLL_MINUTES), second=0))

    @callback
    def _catchup(_now: datetime) -> None:
        # A background task, so it is cancelled if the entry unloads mid-wait.
        entry.async_create_background_task(hass, importer.async_catchup(), f"{DOMAIN} catch-up")

    entry.async_on_unload(
        async_track_time_change(hass, _catchup, minute=list(CATCHUP_MINUTES), second=0)
    )
    # Only a change to the options (tariff, cost source) matters. A new password
    # (re-login) changes the entry's data, which also fires the update
    # listeners, and must leave the cost history alone.
    options_now = dict(entry.options)

    async def _on_entry_updated(hass: HomeAssistant, entry: GlowConfigEntry) -> None:
        if dict(entry.options) != options_now:
            await _async_options_updated(hass, entry, options_now)

    entry.async_on_unload(entry.add_update_listener(_on_entry_updated))
    return True


WELCOME_MESSAGE = """\
UK Smart Meter Statistics is set up. What happens now:

1. **History is being fetched.** It can take several minutes (longer for years \
of data). Glowmarkt receives your meter's data hours late, so the newest day \
may look incomplete at first. That is normal.
2. **Add it to your Energy dashboard** when you are ready: Settings → \
Dashboards → Energy, then choose the "Smart meter electricity import" and \
"Smart meter gas" statistics (and their cost statistics) for your grid and \
gas sources.
3. **Enter your tariff** under Settings → Devices & services → UK Smart Meter \
Statistics → Configure, so cost includes your standing charge.
4. **Problems** (data stopped, permission about to run out) appear in \
Settings → Repairs."""


ENERGY_MESSAGES = {
    ADDED: "Your electricity (and gas, if you have it) are now on the Energy dashboard. "
    "Cost shows once the first import has finished.",
    ALREADY_SET_UP: "Your Energy dashboard already has a grid or gas source, so it was left "
    "alone. To use these statistics instead, edit it under Settings → Dashboards → Energy "
    'and pick the "Smart meter" statistics.',
    UNAVAILABLE: "The statistics could not be added to the Energy dashboard automatically. "
    'Add them under Settings → Dashboards → Energy: pick the "Smart meter electricity '
    'import" and gas statistics for your grid and gas sources.',
}


async def _first_import(
    hass: HomeAssistant,
    entry: GlowConfigEntry,
    importer: StatisticsImporter,
    entities: list[VirtualEntity],
) -> None:
    """The first import, then (if asked at setup) the Energy dashboard step, once."""
    await importer.async_update()
    if not entry.data.get(DATA_ADD_ENERGY):
        return
    outcome = await async_add_to_energy_dashboard(hass, entities, dict(entry.options))
    persistent_notification.async_create(
        hass,
        ENERGY_MESSAGES[outcome],
        title="UK Smart Meter Statistics: Energy dashboard",
        notification_id=f"{DOMAIN}_energy_{entry.entry_id}",
    )
    data = {key: value for key, value in entry.data.items() if key != DATA_ADD_ENERGY}
    hass.config_entries.async_update_entry(entry, data=data)


def _show_welcome(hass: HomeAssistant, entry: GlowConfigEntry) -> None:
    """Tell a new user what to do next, once, then forget the flag."""
    persistent_notification.async_create(
        hass,
        WELCOME_MESSAGE,
        title="UK Smart Meter Statistics: next steps",
        notification_id=f"{DOMAIN}_welcome_{entry.entry_id}",
    )
    data = {key: value for key, value in entry.data.items() if key != DATA_WELCOME}
    hass.config_entries.async_update_entry(entry, data=data)


def _remove_ignored(
    hass: HomeAssistant,
    entry: GlowConfigEntry,
    device_registry: dr.DeviceRegistry,
    ignored: set[str],
) -> None:
    """Take the devices, entities and warnings of ignored properties away."""
    ignored_ids = {(DOMAIN, ve_id) for ve_id in ignored}
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        if device.identifiers & ignored_ids:
            device_registry.async_remove_device(device.id)
    registry = ir.async_get(hass)
    for domain, issue_id in list(registry.issues):
        if domain == DOMAIN and entry.entry_id in issue_id and any(v in issue_id for v in ignored):
            ir.async_delete_issue(hass, DOMAIN, issue_id)


async def _async_options_updated(
    hass: HomeAssistant, entry: GlowConfigEntry, old_options: dict[str, Any]
) -> None:
    """Tariff or cost source changed: arrange the cost history it affects, then reload.

    Only the days priced differently by the change are priced again; the
    importer does that on its first pass after the reload.
    """
    with restarting(hass, entry):
        importer = entry.runtime_data.importer
        await importer.async_options_changed(old_options, entry.options)
        # The reloaded account reads the log back from storage.
        await importer.activity.async_save_now()
        await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: GlowConfigEntry) -> bool:
    """Remove the sensors (and the sidebar page, if no other account shows it).

    The import timer is stopped by ``async_on_unload``.
    """
    async_hide_panel_unless_wanted(hass, entry)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: GlowConfigEntry) -> None:
    """Clear this account's warnings and saved meter readings when it is deleted."""
    async_hide_panel_unless_wanted(hass, entry)
    await MeterReadingStore(hass, entry.entry_id).async_remove()
    await RepriceStore(hass, entry.entry_id).async_remove()
    await FixedPricesStore(hass, entry.entry_id).async_remove()
    await ActivityLog(hass, entry.entry_id).async_remove()
    persistent_notification.async_dismiss(hass, f"{DOMAIN}_welcome_{entry.entry_id}")
    persistent_notification.async_dismiss(hass, f"{DOMAIN}_energy_{entry.entry_id}")
    registry = ir.async_get(hass)
    for domain, issue_id in list(registry.issues):
        if domain == DOMAIN and entry.entry_id in issue_id:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
