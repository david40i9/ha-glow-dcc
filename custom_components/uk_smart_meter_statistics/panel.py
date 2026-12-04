"""The "Smart meter" page in the sidebar.

Home Assistant has no supported way for an integration to create a
dashboard, but it does let one add its own page to the sidebar (HACS did this
for years). So this integration serves a small JavaScript page
(``frontend/panel.js``) and registers it as a sidebar panel.

The page draws Home Assistant's own built-in cards: tiles for today,
yesterday, the rates and the meter reading, and statistic graphs for the
hourly and daily history. Which cards, and for which entities, is worked out
here in Python (``panel_layout``) and sent to the page over a websocket
command, so the JavaScript only draws what it is given.

There is one page for the whole integration, showing every loaded account.
It is in the sidebar while at least one account has "Show the Smart meter
page" on (the default) under Configure.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING, Any

import probatio as vol
from homeassistant.components import frontend, panel_custom
from homeassistant.components.http.server import StaticPathConfig
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import websocket_command
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, OPT_SHOW_PANEL, device_name
from .meter_reading import READING_METERS
from .sensor import has_cost, meters
from .statistics import Pairing, statistic_id

if TYPE_CHECKING:
    from . import GlowConfigEntry

PANEL_URL_PATH = "smart-meter"
PANEL_TITLE = "Smart meter"
PANEL_ICON = "mdi:meter-electric"
WEBCOMPONENT = "uk-smart-meter-panel"
STATIC_URL = f"/{DOMAIN}/panel.js"
PANEL_JS = Path(__file__).parent / "frontend" / "panel.js"
WS_TYPE = f"{DOMAIN}/panel"
# Set in hass.data once the JavaScript file is being served. A static path
# can't be removed again, so it is registered once per Home Assistant run.
_STATIC_SERVED = f"{DOMAIN}_panel_static"

METER_ICONS = {
    "electricity_import": "mdi:transmission-tower-import",
    "electricity_export": "mdi:transmission-tower-export",
    "gas": "mdi:fire",
}
METER_TITLES = {
    "electricity_import": "Electricity import",
    "electricity_export": "Electricity export",
    "gas": "Gas",
}
# Tile names, in the order they are shown. Keys are the sensor keys.
TILES = {
    "usage_today": "Today",
    "usage_yesterday": "Yesterday",
    "cost_today": "Cost today",
    "cost_yesterday": "Cost yesterday",
    "unit_rate": "Unit rate",
    "standing_charge": "Standing charge",
    "last_half_hour": "Last half hour",
    "meter_reading": "Meter reading (estimated)",
    "latest_data": "Latest data",
}


def shows_panel(entry: GlowConfigEntry) -> bool:
    """Whether this account wants the page in the sidebar (on unless turned off)."""
    return bool(entry.options.get(OPT_SHOW_PANEL, True))


# ------------------------------------------------------------------- layout


def _meter_card(
    registry: er.EntityRegistry,
    ve_id: str,
    pairing: Pairing,
    usage_id: str,
    cost_id: str | None,
) -> dict[str, Any] | None:
    """One meter's cards, stacked: a heading, the tiles and the graphs."""

    def entity_id(domain: str, kind: str) -> str | None:
        found = registry.async_get_entity_id(domain, DOMAIN, f"{ve_id}_{pairing.usage.key}_{kind}")
        if found is None:
            return None
        reg_entry = registry.async_get(found)
        return None if reg_entry is None or reg_entry.disabled else found

    tiles = []
    for kind, name in TILES.items():
        if kind == "meter_reading" and pairing.usage.key not in READING_METERS:
            continue
        if (found := entity_id("sensor", kind)) is not None:
            tiles.append({"type": "tile", "entity": found, "name": name})
    stale = entity_id("binary_sensor", "stale_data")
    if stale is not None:
        tiles.append({"type": "tile", "entity": stale, "name": "No new data"})
    if not tiles:  # nothing of this meter's is enabled
        return None

    usage_sid = statistic_id(pairing.usage, usage_id)
    cards: list[dict[str, Any]] = [
        {
            "type": "heading",
            "heading": METER_TITLES[pairing.usage.key],
            "icon": METER_ICONS[pairing.usage.key],
        },
        {"type": "grid", "columns": 2, "square": False, "cards": tiles},
        _graph("Hourly use, last 2 days", usage_sid, "hour", 2),
        _graph("Daily use, last 30 days", usage_sid, "day", 30),
    ]
    if cost_id is not None and pairing.cost is not None:
        cost_sid = statistic_id(pairing.cost, cost_id)
        cards.append(_graph("Daily cost, last 30 days", cost_sid, "day", 30))
    return {"type": "vertical-stack", "cards": cards}


def _graph(title: str, sid: str, period: str, days: int) -> dict[str, Any]:
    """A bar chart of how much a statistic went up in each hour or day."""
    return {
        "type": "statistics-graph",
        "title": title,
        "entities": [sid],
        "period": period,
        "days_to_show": days,
        "chart_type": "bar",
        "stat_types": ["change"],
        "hide_legend": True,
    }


def panel_layout(hass: HomeAssistant) -> dict[str, Any]:
    """What the page shows: per property, one stack of cards per meter."""
    registry = er.async_get(hass)
    properties: list[dict[str, Any]] = []
    entries: list[GlowConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    for entry in entries:
        by_property: dict[str, tuple[str, list[dict[str, Any]]]] = {}
        for entity, pairing, usage in meters(entry.runtime_data.virtual_entities):
            resources = {r.classifier: r for r in entity.resources}
            cost_id = None
            if has_cost(entry, pairing, resources):
                cost = resources.get(pairing.cost_classifier or "")
                cost_id = (cost or usage).resource_id
            card = _meter_card(registry, entity.ve_id, pairing, usage.resource_id, cost_id)
            if card is not None:
                title = device_name(entity.name)
                by_property.setdefault(entity.ve_id, (title, []))[1].append(card)
        properties.extend({"title": title, "cards": cards} for title, cards in by_property.values())
    return {"properties": properties}


@websocket_command({vol.Required("type"): WS_TYPE})
@callback
def ws_panel_layout(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the page its layout."""
    connection.send_result(msg["id"], panel_layout(hass))


# ------------------------------------------------------- sidebar register


async def async_show_panel(hass: HomeAssistant) -> None:
    """Serve the page and put it in the sidebar, if it isn't there already."""
    if frontend.async_panel_exists(hass, PANEL_URL_PATH):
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


def _file_hash() -> str:
    return hashlib.sha256(PANEL_JS.read_bytes()).hexdigest()[:12]


@callback
def async_hide_panel_unless_wanted(hass: HomeAssistant, leaving: GlowConfigEntry) -> None:
    """Take the page out of the sidebar when no other loaded account wants it."""
    entries: list[GlowConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    if any(shows_panel(e) for e in entries if e.entry_id != leaving.entry_id):
        return
    frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
