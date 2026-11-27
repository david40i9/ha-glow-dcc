"""Helpers shared by the Home Assistant level tests."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.uk_smart_meter_statistics.const import API_BASE_URL

from .conftest import load_fixture

BASE = API_BASE_URL
ACCOUNT_ID = "00000000-0000-4000-8000-0000000000ac"
FAR_FUTURE = int(datetime(2030, 1, 1, tzinfo=UTC).timestamp())
VE_RESOURCES = re.compile(rf"^{re.escape(BASE)}/virtualentity/[^/]+/resources$")


def login_ok(account_id: str = ACCOUNT_ID) -> dict[str, Any]:
    """A made-up successful login response (shape from the official guide)."""
    return {"valid": True, "token": "test-token", "exp": FAR_FUTURE, "accountId": account_id}


def mock_account(
    mocked: AiohttpClientMocker,
    *,
    login_status: int = 200,
    login: dict[str, Any] | None = None,
    entities: Any = None,
    resources: Any = None,
    consents: Any = None,
) -> None:
    """Register the calls the integration makes when it logs in and looks for meters."""
    mocked.post(
        f"{BASE}/auth",
        status=login_status,
        json=login if login is not None else login_ok(),
    )
    mocked.get(
        f"{BASE}/virtualentity",
        json=entities if entities is not None else load_fixture("virtualentity.json"),
    )
    mocked.get(
        VE_RESOURCES,
        json=resources if resources is not None else load_fixture("virtualentity_resources.json"),
    )
    mocked.get(
        f"{BASE}/user/verification/status",
        json=consents if consents is not None else load_fixture("verification_status.json"),
    )
    # The half-hourly "fetch new data" request. Register your own before this
    # to change it: the first matching mock wins.
    mocked.get(
        re.compile(rf"^{re.escape(BASE)}/resource/[^/]+/catchup$"),
        json=load_fixture("catchup.json"),
    )


FIRST_TIME = re.compile(rf"^{re.escape(BASE)}/resource/[^/]+/first-time$")


def no_data(mocked: AiohttpClientMocker) -> None:
    """Glowmarkt holds no readings for any resource (so nothing is imported)."""
    mocked.get(FIRST_TIME, json={"data": {}})
