"""Glow DCC: smart meter data from the Hildebrand Glowmarkt (Bright) API.

The domain is ``ha_glow_dcc`` so it can be installed next to the existing
``hildebrandglow_dcc`` integration without either one touching the other.

This alpha logs in, finds your meters and shows one device per property.
Statistics import and sensors arrive in later releases.
"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import GlowmarktAuthError, GlowmarktClient, GlowmarktError, VirtualEntity
from .const import DOMAIN, SUPPORTED_CLASSIFIERS

__all__ = ["DOMAIN"]


@dataclass(slots=True)
class GlowRuntimeData:
    """What a loaded config entry keeps in memory."""

    client: GlowmarktClient
    virtual_entities: list[VirtualEntity]


type GlowConfigEntry = ConfigEntry[GlowRuntimeData]


def supported(entities: list[VirtualEntity]) -> list[VirtualEntity]:
    """Only the properties that have electricity or gas data we understand."""
    return [
        entity
        for entity in entities
        if any(r.classifier in SUPPORTED_CLASSIFIERS for r in entity.resources)
    ]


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

    entry.runtime_data = GlowRuntimeData(client=client, virtual_entities=entities)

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
    return True


async def async_unload_entry(hass: HomeAssistant, entry: GlowConfigEntry) -> bool:
    """Nothing to unload yet: no platforms are set up."""
    return True
