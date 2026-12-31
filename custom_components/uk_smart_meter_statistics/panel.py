"""The "UK Smart meter" page in the sidebar.

Home Assistant has no supported way for an integration to create a
dashboard, but it does let one add its own page to the sidebar (HACS did this
for years). So this integration serves a small JavaScript page
(``frontend/panel.js``) and registers it as a sidebar panel.

The page has three tabs: each meter's history, an overview with the state of
the link to Bright (Glowmarkt) and a log of what happened, and (for
administrators) the settings. It draws its own charts in plain SVG from the
long-term statistics, so it needs no chart library and no cards installed.
What it shows, for which entities and statistics, is worked out here and sent
over two websocket commands: ``panel`` (the meters) and ``status`` (the Bright
link and the log). The Settings tab has its own commands, in ``settings.py``.

There is one page for the whole integration, showing every loaded account.
It is in the sidebar while at least one account has "Show the Smart meter
page" on (the default) under Configure.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import probatio as vol
from homeassistant.components import frontend, panel_custom
from homeassistant.components.http.server import StaticPathConfig
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import websocket_command
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import DOMAIN, OPT_SHOW_PANEL, POLL_MINUTES
from .meter_reading import READING_METERS
from .sensor import has_cost, meters
from .statistics import statistic_id
from .tariff import periods_from_options

if TYPE_CHECKING:
    from . import GlowConfigEntry

_LOGGER = logging.getLogger(__name__)

# Specific enough not to clash with a dashboard someone made themselves.
PANEL_URL_PATH = "uk-smart-meter"
PANEL_TITLE = "UK Smart meter"
PANEL_ICON = "mdi:meter-electric"
WEBCOMPONENT = "uk-smart-meter-panel"
STATIC_URL = f"/{DOMAIN}/panel.js"
PANEL_JS = Path(__file__).parent / "frontend" / "panel.js"
WS_TYPE = f"{DOMAIN}/panel"
WS_STATUS = f"{DOMAIN}/status"
# Set in hass.data once the JavaScript file is being served. A static path
# can't be removed again, so it is registered once per Home Assistant run.
_STATIC_SERVED = f"{DOMAIN}_panel_static"
# Set in hass.data while this integration's page is in the sidebar. Only a page
# it added itself is ever removed, never a dashboard someone else put at the
# same address.
_PANEL_ADDED = f"{DOMAIN}_panel_added"
# In hass.data: the accounts being reloaded after a change of settings.
_RESTARTING = f"{DOMAIN}_restarting"

METER_TITLES = {
    "electricity_import": "Electricity import",
    "electricity_export": "Electricity export",
    "gas": "Gas",
}
# The sensors the page reads, by sensor key (binary sensor: "stale_data").
ENTITY_KINDS = (
    "usage_today",
    "usage_yesterday",
    "cost_today",
    "cost_yesterday",
    "unit_rate",
    "standing_charge",
    "last_half_hour",
    "meter_reading",
    "latest_data",
)


def shows_panel(entry: GlowConfigEntry) -> bool:
    """Whether this account wants the page in the sidebar (on unless turned off)."""
    return bool(entry.options.get(OPT_SHOW_PANEL, True))


# ------------------------------------------------------------------- layout


def _entity_ids(registry: er.EntityRegistry, ve_id: str, key: str) -> dict[str, str]:
    """The meter's enabled entities, by kind."""
    found: dict[str, str] = {}
    wanted = [("sensor", kind) for kind in ENTITY_KINDS] + [("binary_sensor", "stale_data")]
    for domain, kind in wanted:
        if kind == "meter_reading" and key not in READING_METERS:
            continue
        entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{ve_id}_{key}_{kind}")
        reg_entry = registry.async_get(entity_id) if entity_id else None
        if entity_id is not None and reg_entry is not None and not reg_entry.disabled:
            found[kind] = entity_id
    return found


def _offpeak(entry: GlowConfigEntry, key: str) -> list[dict[str, str | None]]:
    """Your tariff's off-peak windows, per period, for colouring the charts.

    A single-rate period is listed too, with no times, so the split stops
    on the day you move to a single-rate tariff.
    """
    windows: list[dict[str, str | None]] = []
    for period in periods_from_options(entry.options, key):
        two = period.has_offpeak and period.offpeak_start and period.offpeak_end
        windows.append(
            {
                "start": period.start.isoformat(),
                "from": period.offpeak_start.strftime("%H:%M")
                if two and period.offpeak_start
                else None,
                "to": period.offpeak_end.strftime("%H:%M") if two and period.offpeak_end else None,
            }
        )
    return windows


def panel_layout(hass: HomeAssistant) -> dict[str, Any]:
    """What the page shows: each property's meters, their entities and statistics."""
    registry = er.async_get(hass)
    properties: list[dict[str, Any]] = []
    entries: list[GlowConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    for entry in entries:
        by_property: dict[str, dict[str, Any]] = {}
        for entity, pairing, usage in meters(entry.runtime_data.virtual_entities):
            key = pairing.usage.key
            found = _entity_ids(registry, entity.ve_id, key)
            if not found:  # nothing of this meter's is enabled
                continue
            resources = {r.classifier: r for r in entity.resources}
            cost_sid = None
            if pairing.cost is not None and has_cost(entry, pairing, resources):
                cost = resources.get(pairing.cost_classifier or "")
                cost_sid = statistic_id(pairing.cost, (cost or usage).resource_id)
            prop = by_property.setdefault(
                entity.ve_id, {"title": entity.name or "Smart meter", "meters": []}
            )
            prop["meters"].append(
                {
                    "key": key,
                    "title": METER_TITLES[key],
                    "entities": found,
                    "usage_statistic": statistic_id(pairing.usage, usage.resource_id),
                    "cost_statistic": cost_sid,
                    "offpeak": _offpeak(entry, key),
                }
            )
        properties.extend(by_property.values())
    return {"properties": properties}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def next_poll(now: datetime) -> datetime:
    """The next time an import pass starts (polls run at fixed minutes past)."""
    base = now.replace(second=0, microsecond=0)
    for step in range(1, 61):
        candidate = base + timedelta(minutes=step)
        if candidate.minute in POLL_MINUTES:
            return candidate
    return base + timedelta(hours=1)  # not reached: POLL_MINUTES is never empty


def panel_status(hass: HomeAssistant) -> dict[str, Any]:
    """The link to Bright for each account, its meters' freshness, and the log."""
    now = dt_util.utcnow()
    accounts = []
    entries: list[GlowConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    for entry in entries:
        data = entry.runtime_data
        importer = data.importer
        names = {e.ve_id: e.name or "Smart meter" for e in data.virtual_entities}
        meter_rows = []
        for entity, pairing, usage in meters(data.virtual_entities):
            summary = importer.summaries.get((entity.ve_id, pairing.usage.key))
            missing = summary.missing_half_hours if summary else []
            meter_rows.append(
                {
                    "property": names[entity.ve_id],
                    "title": METER_TITLES[pairing.usage.key],
                    "latest": _iso(summary.latest) if summary else None,
                    "stale": summary.is_stale(now) if summary else None,
                    "missing_half_hours": len(missing),
                    "first_missing": _iso(missing[0]) if missing else None,
                    "refused": usage.resource_id in importer.refused,
                }
            )
        error = importer.last_error
        accounts.append(
            {
                "properties": sorted(set(names.values())),
                "last_attempt": _iso(importer.last_attempt),
                "last_success": _iso(importer.last_success),
                "last_error": {"when": error[0].isoformat(), "message": error[1]}
                if error
                else None,
                "next_poll": next_poll(now).isoformat(),
                "token_expires": _iso(data.client.token_expires),
                "consents": [
                    {
                        "kind": c.kind,
                        "verified": c.verified,
                        "valid_until": _iso(c.valid_until),
                    }
                    for c in importer.consents
                    # Bright keeps old, unverified records that have run out: leave them out.
                    if c.verified or (c.valid_until is not None and c.valid_until > now)
                ],
                "meters": meter_rows,
                "activity": importer.activity.newest_first(),
            }
        )
    return {"accounts": accounts}


@websocket_command({vol.Required("type"): WS_TYPE})
@callback
def ws_panel_layout(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the page its meters."""
    connection.send_result(msg["id"], panel_layout(hass))


@websocket_command({vol.Required("type"): WS_STATUS})
@callback
def ws_panel_status(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the page the state of the link to Bright and the log."""
    connection.send_result(msg["id"], panel_status(hass))


# ------------------------------------------------------- sidebar register


async def async_show_panel(hass: HomeAssistant) -> None:
    """Serve the page and put it in the sidebar, if it isn't there already.

    If something else is already at the page's address (a dashboard someone
    made, say), that is left alone and the page isn't added.
    """
    if hass.data.get(_PANEL_ADDED):
        return
    if frontend.async_panel_exists(hass, PANEL_URL_PATH):
        _LOGGER.warning(
            "The %s page isn't in the sidebar: something else already uses the address /%s",
            PANEL_TITLE,
            PANEL_URL_PATH,
        )
        return
    if not hass.data.get(_STATIC_SERVED) and hass.http is not None:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(PANEL_JS), cache_headers=False)]
        )
        hass.data[_STATIC_SERVED] = True
    # The file's hash in the address makes browsers, and the phone app, fetch
    # the new page after an update instead of a stale cached copy.
    digest = await hass.async_add_executor_job(_file_hash)
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=WEBCOMPONENT,
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        module_url=f"{STATIC_URL}?v={digest}",
        require_admin=False,
    )
    hass.data[_PANEL_ADDED] = True


def _file_hash() -> str:
    return hashlib.sha256(PANEL_JS.read_bytes()).hexdigest()[:12]


@callback
def is_restarting(hass: HomeAssistant, entry: GlowConfigEntry) -> bool:
    """Whether a change of settings is still being put into effect."""
    return entry.entry_id in hass.data.get(_RESTARTING, ())


@contextmanager
def restarting(hass: HomeAssistant, entry: GlowConfigEntry) -> Iterator[None]:
    """Mark the account as reloading after a change of settings."""
    accounts: set[str] = hass.data.setdefault(_RESTARTING, set())
    accounts.add(entry.entry_id)
    try:
        yield
    finally:
        accounts.discard(entry.entry_id)


async def async_reload_keeping_page(hass: HomeAssistant, entry: GlowConfigEntry) -> None:
    """Reload the account without taking the page away from whoever is on it."""
    with restarting(hass, entry):
        await hass.config_entries.async_reload(entry.entry_id)


@callback
def async_hide_panel_unless_wanted(hass: HomeAssistant, leaving: GlowConfigEntry) -> None:
    """Take the page out of the sidebar when no other loaded account wants it.

    Only a page this integration added is removed. It stays while an account
    that shows it reloads after a change of settings: Home Assistant sends
    anyone looking at a page that goes away to their default dashboard, and
    the change was probably made on this page.
    """
    if not hass.data.get(_PANEL_ADDED):
        return
    if is_restarting(hass, leaving) and shows_panel(leaving):
        return
    entries: list[GlowConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    if any(shows_panel(e) for e in entries if e.entry_id != leaving.entry_id):
        return
    frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
    hass.data.pop(_PANEL_ADDED, None)
