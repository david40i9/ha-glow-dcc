"""Config flow for UK Smart Meter Statistics: set up from Settings > Devices & services."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import probatio as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    DateSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
    TimeSelector,
)

from .api import (
    GlowmarktAuthError,
    GlowmarktClient,
    GlowmarktError,
)
from .const import (
    DATA_ADD_ENERGY,
    DATA_WELCOME,
    DEFAULT_RECHECK_DAYS,
    DOMAIN,
    OPT_IGNORED,
    OPT_RECHECK_DAYS,
    OPT_SHOW_PANEL,
    RECHECK_CHOICES,
    SUPPORTED_CLASSIFIERS,
)
from .energy import ADDED, ALREADY_SET_UP, async_add_to_energy_dashboard
from .statistics import REPRICE_ALL, REPRICE_FROM, REPRICE_KEEP
from .tariff import (
    OPT_COST_SOURCE,
    OPT_TARIFFS,
    SOURCE_GLOW,
    SOURCE_TARIFF,
    TariffPeriod,
    periods_from_options,
)

# Meters you can enter a tariff for, by statistics series key.
TARIFF_METERS: dict[str, str] = {
    "electricity_import": "Electricity import",
    "gas": "Gas",
}

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
        ),
    }
)
REAUTH_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
        ),
    }
)


class NoMetersError(Exception):
    """Login worked but the account has no electricity or gas data."""


async def validate_login(hass: HomeAssistant, username: str, password: str) -> str:
    """Log in, check there is at least one meter, and return a stable account ID."""
    client = GlowmarktClient(async_get_clientsession(hass), username, password)
    entities = await client.get_virtual_entities()
    if not any(
        resource.classifier in SUPPORTED_CLASSIFIERS
        for entity in entities
        for resource in entity.resources
    ):
        raise NoMetersError
    return client.account_id or username.strip().lower()


class GlowDccConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for the Bright login and check it before saving."""

    VERSION = 1
    MINOR_VERSION = 1

    _login: dict[str, str]

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> GlowDccOptionsFlow:
        """Tariff and cost settings."""
        return GlowDccOptionsFlow()

    async def _try_login(self, username: str, password: str) -> tuple[str | None, dict[str, str]]:
        errors: dict[str, str] = {}
        try:
            return await validate_login(self.hass, username, password), errors
        except GlowmarktAuthError:
            errors["base"] = "invalid_auth"
        except NoMetersError:
            errors["base"] = "no_meters"
        except GlowmarktError:
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error while checking the Glowmarkt login")
            errors["base"] = "unknown"
        return None, errors

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """First step: email and password."""
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            account_id, errors = await self._try_login(username, user_input[CONF_PASSWORD])
            if account_id is not None:
                await self.async_set_unique_id(account_id)
                self._abort_if_unique_id_configured()
                self._login = {CONF_USERNAME: username, CONF_PASSWORD: user_input[CONF_PASSWORD]}
                return await self.async_step_choices()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, {CONF_USERNAME: (user_input or {}).get(CONF_USERNAME, "")}
            ),
            errors=errors,
        )

    async def async_step_choices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Second step: the Energy dashboard and the sidebar page."""
        if user_input is None:
            return self.async_show_form(
                step_id="choices",
                data_schema=vol.Schema(
                    {
                        vol.Required(DATA_ADD_ENERGY, default=False): BooleanSelector(),
                        vol.Required(OPT_SHOW_PANEL, default=True): BooleanSelector(),
                    }
                ),
            )
        return self.async_create_entry(
            title=self._login[CONF_USERNAME],
            data={
                **self._login,
                DATA_WELCOME: True,
                DATA_ADD_ENERGY: bool(user_input[DATA_ADD_ENERGY]),
            },
            options={
                OPT_RECHECK_DAYS: DEFAULT_RECHECK_DAYS,
                OPT_SHOW_PANEL: bool(user_input[OPT_SHOW_PANEL]),
            },
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Glowmarkt rejected the saved password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password and check it."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            username = entry.data[CONF_USERNAME]
            account_id, errors = await self._try_login(username, user_input[CONF_PASSWORD])
            if account_id is not None:
                await self.async_set_unique_id(account_id)
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                # The update listener ignores a new password, so reload here.
                result = self.async_update_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return result
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )


def _pence(label_max: float = 1000) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=0, max=label_max, step="any", mode=NumberSelectorMode.BOX, unit_of_measurement="p"
        )
    )


def _meter_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[SelectOptionDict(value=k, label=v) for k, v in TARIFF_METERS.items()],
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


ADD_TARIFF_SCHEMA = vol.Schema(
    {
        vol.Required("meter"): _meter_selector(),
        vol.Required("start"): DateSelector(),
        vol.Required("standing_charge"): _pence(),
        vol.Required("unit_rate"): _pence(),
        vol.Optional("offpeak_rate"): _pence(),
        vol.Optional("offpeak_start"): TimeSelector(),
        vol.Optional("offpeak_end"): TimeSelector(),
    }
)


class GlowDccOptionsFlow(OptionsFlow):
    """Enter your tariff and choose where cost comes from."""

    _pending: dict[str, Any]

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Menu."""
        if self.config_entry.state is not ConfigEntryState.LOADED:
            # A change made now would miss what the running account does with
            # it (pricing past days again, the sidebar page), so wait.
            return self.async_abort(reason="not_loaded")
        options = ["add_tariff", "cost_source"]
        if self.config_entry.options.get(OPT_TARIFFS):
            options.insert(1, "remove_tariff")
        if self._properties():
            options.append("ignore_properties")
        options.append("recheck_gaps")
        if self._entities():
            options.append("add_to_energy")
        options.append("sidebar_page")
        return self.async_show_menu(step_id="init", menu_options=options)

    async def async_step_sidebar_page(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show or hide the "UK Smart meter" page in the sidebar."""
        if user_input is not None:
            data = dict(self.config_entry.options)
            data[OPT_SHOW_PANEL] = bool(user_input[OPT_SHOW_PANEL])
            return self.async_create_entry(data=data)
        current = bool(self.config_entry.options.get(OPT_SHOW_PANEL, True))
        return self.async_show_form(
            step_id="sidebar_page",
            data_schema=vol.Schema(
                {vol.Required(OPT_SHOW_PANEL, default=current): BooleanSelector()}
            ),
        )

    async def async_step_recheck_gaps(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose how far back to look for gaps Glowmarkt has filled in since."""
        if user_input is not None:
            data = dict(self.config_entry.options)
            data[OPT_RECHECK_DAYS] = int(user_input[OPT_RECHECK_DAYS])
            return self.async_create_entry(data=data)
        current = int(self.config_entry.options.get(OPT_RECHECK_DAYS, 0) or 0)
        return self.async_show_form(
            step_id="recheck_gaps",
            data_schema=vol.Schema(
                {
                    vol.Required(OPT_RECHECK_DAYS, default=str(current)): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=str(days), label=label)
                                for days, label in zip(
                                    RECHECK_CHOICES,
                                    ("Off", "Last 30 days", "Last 90 days", "Last year"),
                                    strict=True,
                                )
                            ],
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    def _entities(self) -> list[Any]:
        runtime = getattr(self.config_entry, "runtime_data", None)
        found = getattr(runtime, "virtual_entities", None)
        return list(found) if isinstance(found, list) else []

    async def async_step_add_to_energy(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add the statistics to the Energy dashboard, if it has no grid or gas yet."""
        if user_input is None:
            return self.async_show_form(step_id="add_to_energy", data_schema=vol.Schema({}))
        outcome = await async_add_to_energy_dashboard(
            self.hass, self._entities(), dict(self.config_entry.options)
        )
        reason = {ADDED: "energy_added", ALREADY_SET_UP: "energy_already_set_up"}.get(
            outcome, "energy_unavailable"
        )
        return self.async_abort(reason=reason)

    def _properties(self) -> dict[str, str]:
        """Every property on the account: virtual entity ID to display name."""
        runtime = getattr(self.config_entry, "runtime_data", None)
        found = getattr(runtime, "all_virtual_entities", None) or []
        return {entity.ve_id: entity.name or "Smart meter" for entity in found}

    async def async_step_ignore_properties(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose properties to leave out (for example one that is not yours any more)."""
        properties = self._properties()
        current = [
            ve_id for ve_id in self.config_entry.options.get(OPT_IGNORED, []) if ve_id in properties
        ]
        if user_input is not None:
            data = dict(self.config_entry.options)
            data[OPT_IGNORED] = list(user_input[OPT_IGNORED])
            return self.async_create_entry(data=data)
        return self.async_show_form(
            step_id="ignore_properties",
            data_schema=vol.Schema(
                {
                    vol.Required(OPT_IGNORED, default=current): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=ve_id, label=name)
                                for ve_id, name in properties.items()
                            ],
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    def _save(self, tariffs: dict[str, Any], sources: dict[str, str]) -> ConfigFlowResult:
        data = dict(self.config_entry.options)
        data[OPT_TARIFFS] = tariffs
        data[OPT_COST_SOURCE] = sources
        importer = getattr(getattr(self.config_entry, "runtime_data", None), "importer", None)
        if importer is not None and importer.would_reprice(self.config_entry.options, data):
            self._pending = data
            return self.async_show_form(
                step_id="reprice",
                data_schema=vol.Schema(
                    {
                        vol.Required("mode", default=REPRICE_FROM): SelectSelector(
                            SelectSelectorConfig(
                                options=[
                                    SelectOptionDict(
                                        value=REPRICE_FROM, label="From the first day affected"
                                    ),
                                    SelectOptionDict(value=REPRICE_KEEP, label="Only from now on"),
                                    SelectOptionDict(
                                        value=REPRICE_ALL, label="Rebuild all cost history"
                                    ),
                                ],
                                mode=SelectSelectorMode.LIST,
                            )
                        )
                    }
                ),
            )
        return self.async_create_entry(data=data)

    async def async_step_reprice(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Past days would be priced differently: ask what to do about them."""
        self.config_entry.runtime_data.importer.reprice_mode = (
            user_input["mode"] if user_input else REPRICE_FROM
        )
        return self.async_create_entry(data=self._pending)

    async def async_step_add_tariff(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add (or replace) one tariff period."""
        errors: dict[str, str] = {}
        if user_input is not None:
            offpeak = [user_input.get(k) for k in ("offpeak_rate", "offpeak_start", "offpeak_end")]
            if any(v not in (None, "") for v in offpeak) and not all(
                v not in (None, "") for v in offpeak
            ):
                errors["base"] = "offpeak_incomplete"
            elif user_input.get("offpeak_start") and (
                user_input["offpeak_start"] == user_input["offpeak_end"]
            ):
                errors["base"] = "offpeak_empty"
            else:
                period = TariffPeriod.from_dict(
                    {
                        "start": user_input["start"],
                        "standing_charge": user_input["standing_charge"],
                        "unit_rate": user_input["unit_rate"],
                        "offpeak_rate": user_input.get("offpeak_rate"),
                        "offpeak_start": user_input.get("offpeak_start"),
                        "offpeak_end": user_input.get("offpeak_end"),
                    }
                )
                meter = user_input["meter"]
                tariffs = {
                    key: list(value)
                    for key, value in self.config_entry.options.get(OPT_TARIFFS, {}).items()
                }
                kept = [p for p in tariffs.get(meter, []) if p["start"] != period.start.isoformat()]
                tariffs[meter] = sorted([*kept, period.to_dict()], key=lambda p: p["start"])
                sources = dict(self.config_entry.options.get(OPT_COST_SOURCE, {}))
                return self._save(tariffs, sources)
        return self.async_show_form(
            step_id="add_tariff",
            data_schema=self.add_suggested_values_to_schema(ADD_TARIFF_SCHEMA, user_input or {}),
            errors=errors,
        )

    async def async_step_remove_tariff(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove one or more tariff periods."""
        options = self.config_entry.options
        choices = [
            SelectOptionDict(
                value=f"{meter}|{period.start.isoformat()}",
                label=f"{TARIFF_METERS.get(meter, meter)} {period.describe()}",
            )
            for meter in TARIFF_METERS
            for period in periods_from_options(options, meter)
        ]
        if user_input is not None:
            remove = set(user_input.get("periods", []))
            tariffs = {
                meter: [p for p in periods if f"{meter}|{p['start']}" not in remove]
                for meter, periods in options.get(OPT_TARIFFS, {}).items()
            }
            tariffs = {meter: periods for meter, periods in tariffs.items() if periods}
            sources = {
                meter: source
                for meter, source in options.get(OPT_COST_SOURCE, {}).items()
                if meter in tariffs or source != SOURCE_TARIFF
            }
            return self._save(tariffs, sources)
        return self.async_show_form(
            step_id="remove_tariff",
            data_schema=vol.Schema(
                {
                    vol.Required("periods"): SelectSelector(
                        SelectSelectorConfig(
                            options=choices, multiple=True, mode=SelectSelectorMode.LIST
                        )
                    )
                }
            ),
        )

    async def async_step_cost_source(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose Glowmarkt's cost or your tariff for each meter."""
        options = self.config_entry.options
        current = options.get(OPT_COST_SOURCE, {})
        errors: dict[str, str] = {}
        if user_input is not None:
            for meter, source in user_input.items():
                if source == SOURCE_TARIFF and not periods_from_options(options, meter):
                    errors[meter] = "no_tariff"
            if not errors:
                return self._save(dict(options.get(OPT_TARIFFS, {})), dict(user_input))
        source_selector = SelectSelector(
            SelectSelectorConfig(
                options=[
                    SelectOptionDict(value=SOURCE_GLOW, label="Glowmarkt's cost"),
                    SelectOptionDict(value=SOURCE_TARIFF, label="My tariff"),
                ],
                mode=SelectSelectorMode.LIST,
            )
        )
        schema = vol.Schema(
            {
                vol.Required(meter, default=current.get(meter, SOURCE_GLOW)): source_selector
                for meter in TARIFF_METERS
            }
        )
        return self.async_show_form(step_id="cost_source", data_schema=schema, errors=errors)
