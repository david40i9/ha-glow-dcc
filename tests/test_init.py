"""The integration loads under its own domain."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from custom_components.ha_glow_dcc.const import DOMAIN


async def test_integration_is_found(hass: HomeAssistant) -> None:
    """Home Assistant finds the integration and reads its manifest."""
    integration = await async_get_integration(hass, DOMAIN)
    assert integration.domain == "ha_glow_dcc"
    # Must never clash with the integration it is meant to run beside.
    assert integration.domain != "hildebrandglow_dcc"
    assert integration.manifest["iot_class"] == "cloud_polling"
