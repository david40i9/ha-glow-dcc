"""Config flow for Glow DCC: set up from Settings > Devices & services."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import probatio as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    GlowmarktAuthError,
    GlowmarktClient,
    GlowmarktError,
)
from .const import DOMAIN, SUPPORTED_CLASSIFIERS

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
                return self.async_create_entry(
                    title=username,
                    data={CONF_USERNAME: username, CONF_PASSWORD: user_input[CONF_PASSWORD]},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, {CONF_USERNAME: (user_input or {}).get(CONF_USERNAME, "")}
            ),
            errors=errors,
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
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )
