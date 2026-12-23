"""The Settings tab of the "UK Smart meter" page.

The page shows the same options as **Configure** and saves them over a few
websocket commands, for administrators only:

* ``settings``: every account's options and what they can be changed to;
* ``settings/tariff``: add, change or remove one tariff period;
* ``settings/options``: change any of the other options;
* ``settings/login``: check a new Bright password (or email) and save it;
* ``settings/energy``: add the statistics to the Energy dashboard.

A change that would price days already gone differently is not saved straight
away: the reply says which days, and the page asks what to do about them and
sends the change again with the answer.

Saving reloads the account. ``busy`` is true until that has finished, so the
page knows when to read everything again.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import date
from typing import TYPE_CHECKING, Any

import probatio as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.const import ERR_INVALID_FORMAT
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .activity import INFO
from .api import GlowmarktAuthError, GlowmarktError
from .config_flow import TARIFF_METERS, NoMetersError, validate_login
from .const import (
    DOMAIN,
    OPT_IGNORED,
    OPT_RECHECK_DAYS,
    OPT_SHOW_PANEL,
    RECHECK_CHOICES,
)
from .energy import async_add_to_energy_dashboard, async_energy_status
from .panel import METER_TITLES, async_reload_keeping_page, is_restarting, shows_panel
from .sensor import has_cost, meters
from .statistics import REPRICE_ALL, REPRICE_FROM, REPRICE_KEEP, statistic_id
from .tariff import (
    OPT_COST_SOURCE,
    OPT_TARIFFS,
    SOURCE_GLOW,
    SOURCE_TARIFF,
    TariffPeriod,
    periods_from_options,
)

if TYPE_CHECKING:
    from . import GlowConfigEntry

WS_SETTINGS = f"{DOMAIN}/settings"
WS_TARIFF = f"{DOMAIN}/settings/tariff"
WS_OPTIONS = f"{DOMAIN}/settings/options"
WS_LOGIN = f"{DOMAIN}/settings/login"
WS_ENERGY = f"{DOMAIN}/settings/energy"

MAX_PENCE = 1000.0  # the same limit as the Configure form
_CLOCK = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
_REPRICE = vol.In([REPRICE_FROM, REPRICE_KEEP, REPRICE_ALL])


class SettingsError(Exception):
    """A change that can't be saved. The message is shown on the page."""


# ----------------------------------------------------------------- checking


def _pence(value: Any, label: str) -> float:
    # bool is a kind of int in Python, but True is not a price.
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise SettingsError(f"Enter the {label} as a number of pence.")
    if not 0 <= value <= MAX_PENCE:
        raise SettingsError(f"The {label} must be between 0 and {MAX_PENCE:g}p.")
    return float(value)


def check_period(raw: Mapping[str, Any]) -> TariffPeriod:
    """One tariff period from the page, or a ``SettingsError`` saying what is wrong."""
    try:
        start = date.fromisoformat(str(raw.get("start") or ""))
    except ValueError:
        raise SettingsError("Choose the day these prices start.") from None
    period: dict[str, Any] = {
        "start": start.isoformat(),
        "standing_charge": _pence(raw.get("standing_charge"), "standing charge"),
        "unit_rate": _pence(raw.get("unit_rate"), "unit rate"),
    }
    offpeak = [raw.get(key) for key in ("offpeak_rate", "offpeak_start", "offpeak_end")]
    if any(value not in (None, "") for value in offpeak):
        rate, begins, ends = offpeak
        if any(value in (None, "") for value in offpeak):
            raise SettingsError("Fill in the off-peak rate and both of its times.")
        if not all(isinstance(t, str) and _CLOCK.fullmatch(t) for t in (begins, ends)):
            raise SettingsError("Enter the off-peak times like 23:00.")
        if begins == ends:
            raise SettingsError("Off-peak can't start and end at the same time.")
        period |= {
            "offpeak_rate": _pence(rate, "off-peak rate"),
            "offpeak_start": begins,
            "offpeak_end": ends,
        }
    return TariffPeriod.from_dict(period)


def change_tariff(
    options: Mapping[str, Any], meter: str, period: TariffPeriod | None, replaces: str | None
) -> dict[str, Any]:
    """The options with one period added, changed (``replaces``) or removed (no ``period``)."""
    tariffs = {key: list(value) for key, value in options.get(OPT_TARIFFS, {}).items()}
    sources = dict(options.get(OPT_COST_SOURCE, {}))
    before = tariffs.get(meter, [])
    kept = [p for p in before if p["start"] != replaces]
    if replaces is not None and len(kept) == len(before):
        raise SettingsError("That tariff period has already gone. Refresh the page.")
    if period is not None:
        start = period.start.isoformat()
        if any(p["start"] == start for p in kept):
            raise SettingsError("Another period already starts on that day. Edit that one instead.")
        kept.append(period.to_dict())
    if kept:
        tariffs[meter] = sorted(kept, key=lambda p: p["start"])
    else:
        tariffs.pop(meter, None)
        # With no tariff left there is nothing to price from.
        if sources.get(meter) == SOURCE_TARIFF:
            sources.pop(meter)
    return {**options, OPT_TARIFFS: tariffs, OPT_COST_SOURCE: sources}


def change_options(
    options: Mapping[str, Any], changes: Mapping[str, Any], property_ids: set[str]
) -> dict[str, Any]:
    """The options with the page's changes made (their types are checked already)."""
    new = dict(options)
    for key in (OPT_RECHECK_DAYS, OPT_SHOW_PANEL):
        if key in changes:
            new[key] = changes[key]
    if OPT_IGNORED in changes:
        ignored = list(dict.fromkeys(changes[OPT_IGNORED]))
        if not set(ignored) <= property_ids:
            raise SettingsError("That property isn't on this Bright account any more.")
        new[OPT_IGNORED] = ignored
    if OPT_COST_SOURCE in changes:
        for meter, source in changes[OPT_COST_SOURCE].items():
            if source == SOURCE_TARIFF and not periods_from_options(options, meter):
                raise SettingsError("Add your tariff for this meter first.")
        new[OPT_COST_SOURCE] = {**options.get(OPT_COST_SOURCE, {}), **changes[OPT_COST_SOURCE]}
    return new


# ------------------------------------------------------------------ reading


def _glow_prices(entry: GlowConfigEntry, meter: str) -> dict[str, float] | None:
    """Glowmarkt's own flat tariff for a meter, to start a new period from."""
    for (_ve_id, key), summary in entry.runtime_data.importer.summaries.items():
        tariff = summary.glow_tariff
        if (
            key == meter
            and tariff is not None
            and tariff.rate is not None
            and tariff.standing_charge is not None
            and not tariff.windows
        ):
            return {"unit_rate": tariff.rate, "standing_charge": tariff.standing_charge}
    return None


def _tariff_meters(entry: GlowConfigEntry, loaded: bool) -> list[dict[str, Any]]:
    """Each meter that can have a tariff: its periods, cost source and statistics."""
    statistics: dict[str, list[dict[str, str | None]]] = {}
    if loaded:
        for entity, pairing, usage in meters(entry.runtime_data.virtual_entities):
            resources = {r.classifier: r for r in entity.resources}
            cost_sid = None
            if pairing.cost is not None and has_cost(entry, pairing, resources):
                cost = resources.get(pairing.cost_classifier or "")
                cost_sid = statistic_id(pairing.cost, (cost or usage).resource_id)
            statistics.setdefault(pairing.usage.key, []).append(
                {"usage": statistic_id(pairing.usage, usage.resource_id), "cost": cost_sid}
            )
    return [
        {
            "key": key,
            "title": METER_TITLES[key],
            "source": entry.options.get(OPT_COST_SOURCE, {}).get(key, SOURCE_GLOW),
            "periods": [p.to_dict() for p in periods_from_options(entry.options, key)],
            "glow": _glow_prices(entry, key) if loaded else None,
            "statistics": statistics.get(key, []),
        }
        for key in TARIFF_METERS
        if key in statistics or periods_from_options(entry.options, key)
    ]


def _readings(hass: HomeAssistant, entry: GlowConfigEntry) -> list[dict[str, Any]]:
    """The estimated meter reading sensors, and the reading each one counts from."""
    registry = er.async_get(hass)
    found = []
    for entity, pairing, _usage in meters(entry.runtime_data.virtual_entities):
        key = pairing.usage.key
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entity.ve_id}_{key}_meter_reading"
        )
        reg_entry = registry.async_get(entity_id) if entity_id else None
        if reg_entry is None or reg_entry.disabled:
            continue
        saved = entry.runtime_data.meter_readings.get(entity.ve_id, key)
        found.append(
            {
                "entity_id": entity_id,
                "title": METER_TITLES[key],
                "property": entity.name or "Smart meter",
                "reading": saved.reading if saved else None,
                "taken_at": saved.taken_at.isoformat() if saved else None,
            }
        )
    return found


async def async_settings(hass: HomeAssistant) -> dict[str, Any]:
    """Everything the Settings tab shows. Never includes a password."""
    accounts = []
    entries: list[GlowConfigEntry] = hass.config_entries.async_entries(
        DOMAIN, include_ignore=False, include_disabled=False
    )
    for entry in entries:
        loaded = entry.state is ConfigEntryState.LOADED
        options = entry.options
        ignored = set(options.get(OPT_IGNORED, []))
        accounts.append(
            {
                "entry_id": entry.entry_id,
                "username": entry.data[CONF_USERNAME],
                "loaded": loaded,
                "busy": is_restarting(hass, entry),
                "problem": None if loaded else entry.reason,
                "meters": _tariff_meters(entry, loaded),
                "readings": _readings(hass, entry) if loaded else [],
                "recheck_days": int(options.get(OPT_RECHECK_DAYS, 0) or 0),
                "show_panel": shows_panel(entry),
                "properties": [
                    {
                        "id": entity.ve_id,
                        "name": entity.name or "Smart meter",
                        "ignored": entity.ve_id in ignored,
                    }
                    for entity in (entry.runtime_data.all_virtual_entities if loaded else [])
                ],
            }
        )
    return {
        "accounts": accounts,
        "recheck_choices": list(RECHECK_CHOICES),
        "energy": await async_energy_status(hass),
    }


# ------------------------------------------------------------------- saving


def _entry(hass: HomeAssistant, entry_id: str, *, loaded: bool = True) -> GlowConfigEntry:
    """The account being changed, if it can be changed now."""
    entry: GlowConfigEntry | None = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise SettingsError("That Bright account isn't set up any more. Refresh the page.")
    if is_restarting(hass, entry):
        raise SettingsError("Your last change is still being saved. Try again in a moment.")
    if loaded and entry.state is not ConfigEntryState.LOADED:
        raise SettingsError("Glowmarkt can't be reached right now, so this can't be changed yet.")
    return entry


@callback
def _save(
    hass: HomeAssistant,
    entry: GlowConfigEntry,
    new: dict[str, Any],
    reprice: str | None,
    what: str,
) -> dict[str, Any]:
    """Save the options, unless past days are affected and nobody has said what to do."""
    if new == dict(entry.options):
        return {"saved": True}
    importer = entry.runtime_data.importer
    affected = importer.reprice_effect(entry.options, new)
    if affected is not None:
        if reprice is None:
            return {"saved": False, "reprice": affected}
        importer.reprice_mode = reprice
    importer.activity.add(INFO, f"Settings changed: {what}.")
    # The update listener in __init__.py sees the change and reloads the account.
    hass.config_entries.async_update_entry(entry, options=new)
    return {"saved": True}


@websocket_command({vol.Required("type"): WS_SETTINGS})
@require_admin
@async_response
async def ws_settings(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send the options."""
    connection.send_result(msg["id"], await async_settings(hass))


@websocket_command(
    {
        vol.Required("type"): WS_TARIFF,
        vol.Required("entry_id"): str,
        vol.Required("meter"): vol.In(list(TARIFF_METERS)),
        vol.Optional("period"): vol.Any(dict, None),
        vol.Optional("replaces"): vol.Any(str, None),
        vol.Optional("reprice"): _REPRICE,
    }
)
@require_admin
@callback
def ws_tariff(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Add, change or remove one tariff period."""
    raw, replaces, meter = msg.get("period"), msg.get("replaces"), msg["meter"]
    try:
        entry = _entry(hass, msg["entry_id"])
        period = check_period(raw) if raw is not None else None
        new = change_tariff(entry.options, meter, period, replaces)
        verb = "removed" if period is None else "added" if replaces is None else "changed"
        what = f"{TARIFF_METERS[meter].lower()} tariff {verb}"
        result = _save(hass, entry, new, msg.get("reprice"), what)
    except SettingsError as err:
        connection.send_error(msg["id"], ERR_INVALID_FORMAT, str(err))
        return
    connection.send_result(msg["id"], result)


OPTION_NAMES = {
    OPT_COST_SOURCE: "where cost comes from",
    OPT_IGNORED: "ignored properties",
    OPT_RECHECK_DAYS: "re-checking older gaps",
    OPT_SHOW_PANEL: "sidebar page",
}


@websocket_command(
    {
        vol.Required("type"): WS_OPTIONS,
        vol.Required("entry_id"): str,
        vol.Required("changes"): {
            vol.Optional(OPT_COST_SOURCE): {
                vol.In(list(TARIFF_METERS)): vol.In([SOURCE_GLOW, SOURCE_TARIFF])
            },
            vol.Optional(OPT_IGNORED): [str],
            vol.Optional(OPT_RECHECK_DAYS): vol.In(RECHECK_CHOICES),
            vol.Optional(OPT_SHOW_PANEL): bool,
        },
        vol.Optional("reprice"): _REPRICE,
    }
)
@require_admin
@callback
def ws_options(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Change any of the options that aren't a tariff."""
    changes = msg["changes"]
    try:
        entry = _entry(hass, msg["entry_id"])
        property_ids = {e.ve_id for e in entry.runtime_data.all_virtual_entities}
        new = change_options(entry.options, changes, property_ids)
        what = ", ".join(OPTION_NAMES[key] for key in changes)
        result = _save(hass, entry, new, msg.get("reprice"), what)
    except SettingsError as err:
        connection.send_error(msg["id"], ERR_INVALID_FORMAT, str(err))
        return
    connection.send_result(msg["id"], result)


@websocket_command(
    {
        vol.Required("type"): WS_LOGIN,
        vol.Required("entry_id"): str,
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
    }
)
@require_admin
@async_response
async def ws_login(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Check a new Bright login, save it and sign in with it."""
    username, password = msg[CONF_USERNAME].strip(), msg[CONF_PASSWORD]
    try:
        entry = _entry(hass, msg["entry_id"], loaded=False)
        if not username or not password:
            raise SettingsError("Enter both the email address and the password.")
        try:
            account_id = await validate_login(hass, username, password)
        except GlowmarktAuthError:
            raise SettingsError("Bright didn't accept that email address and password.") from None
        except NoMetersError:
            raise SettingsError("That Bright account has no electricity or gas data.") from None
        except GlowmarktError:
            raise SettingsError(
                "Couldn't reach Glowmarkt to check the login. Nothing was changed."
            ) from None
        if entry.unique_id != account_id:
            raise SettingsError(
                "That login is for a different Bright account. Add it as a new one under "
                "Settings → Devices & services instead."
            )
        # Checking took a moment: something else may have changed the account since.
        entry = _entry(hass, msg["entry_id"], loaded=False)
    except SettingsError as err:
        connection.send_error(msg["id"], ERR_INVALID_FORMAT, str(err))
        return
    if entry.state is ConfigEntryState.LOADED:
        entry.runtime_data.importer.activity.add(INFO, "Settings changed: Bright login.")
    old_username = entry.data[CONF_USERNAME]
    hass.config_entries.async_update_entry(
        entry,
        # The account is named after its email address, unless you renamed it.
        title=username if entry.title == old_username else entry.title,
        data={**entry.data, CONF_USERNAME: username, CONF_PASSWORD: password},
    )
    # Home Assistant may be asking for this same password: that is answered now.
    for flow in list(entry.async_get_active_flows(hass, {SOURCE_REAUTH})):
        hass.config_entries.flow.async_abort(flow["flow_id"])
    hass.async_create_task(async_reload_keeping_page(hass, entry), f"{DOMAIN} new login")
    connection.send_result(msg["id"], {"saved": True})


@websocket_command({vol.Required("type"): WS_ENERGY, vol.Required("entry_id"): str})
@require_admin
@async_response
async def ws_energy(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Add the statistics to the Energy dashboard, if it has no grid or gas yet."""
    try:
        entry = _entry(hass, msg["entry_id"])
    except SettingsError as err:
        connection.send_error(msg["id"], ERR_INVALID_FORMAT, str(err))
        return
    outcome = await async_add_to_energy_dashboard(
        hass, entry.runtime_data.virtual_entities, dict(entry.options)
    )
    connection.send_result(msg["id"], {"outcome": outcome})


@callback
def async_register_commands(hass: HomeAssistant) -> None:
    """Register the Settings tab's websocket commands."""
    for command in (ws_settings, ws_tariff, ws_options, ws_login, ws_energy):
        websocket_api.async_register_command(hass, command)
