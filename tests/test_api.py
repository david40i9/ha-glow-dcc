"""Tests for the Glowmarkt API client, using anonymised real responses."""

from __future__ import annotations

import asyncio
import itertools
import re
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import aiohttp
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.uk_smart_meter_statistics.api import (
    GlowmarktAuthError,
    GlowmarktClient,
    GlowmarktConnectionError,
    GlowmarktConsentError,
    GlowmarktRequestError,
    RateWindow,
)
from custom_components.uk_smart_meter_statistics.const import API_BASE_URL, BRIGHT_APPLICATION_ID

from .conftest import load_fixture

BASE = API_BASE_URL
ELEC = "00000000-0000-4000-8000-000000000004"
ELEC_COST = "00000000-0000-4000-8000-000000000002"
FAR_FUTURE = int(datetime(2030, 1, 1, tzinfo=UTC).timestamp())
READINGS = re.compile(rf"^{re.escape(BASE)}/resource/[^/]+/readings\?.*$")


def auth_ok(
    token: str = "test-token",  # noqa: S107
    exp: int = FAR_FUTURE,
) -> dict[str, Any]:
    """A made-up successful login response (shape from the official guide)."""
    return {"valid": True, "token": token, "exp": exp, "accountId": "acc"}


def calls(mocked: AiohttpClientMocker, method: str, pattern: str) -> list[tuple[URL, Any]]:
    """(url, headers) of every intercepted call whose URL contains ``pattern``."""
    return [
        (url, headers)
        for meth, url, _data, headers in mocked.mock_calls
        if meth.lower() == method.lower() and pattern in url.path
    ]


def sequence(mocked: AiohttpClientMocker, method: str, url: Any, *specs: dict[str, Any]) -> None:
    """Answer successive calls with each spec in turn; the last one repeats."""
    pending = list(specs)

    async def side_effect(meth: str, req_url: URL, _data: Any) -> AiohttpClientMockResponse:
        spec = pending.pop(0) if len(pending) > 1 else pending[0]
        return AiohttpClientMockResponse(
            meth, req_url, status=spec.get("status", 200), json=spec.get("json")
        )

    mocked.request(method, url, side_effect=side_effect)


@pytest.fixture
async def client(aioclient_mock: AiohttpClientMocker) -> AsyncIterator[GlowmarktClient]:
    session = aioclient_mock.create_session(asyncio.get_running_loop())
    yield GlowmarktClient(session, "user@example.com", "not-a-real-password")
    await session.close()


# --------------------------------------------------------------------- auth


async def test_login_sends_app_id_and_keeps_token(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    await client.authenticate()

    ((_, headers),) = calls(aioclient_mock, "POST", "/auth")
    assert headers["applicationId"] == BRIGHT_APPLICATION_ID
    assert "token" not in headers
    assert client.token_expires == datetime(2030, 1, 1, tzinfo=UTC)


async def test_repr_never_shows_credentials(client: GlowmarktClient) -> None:
    assert "not-a-real-password" not in repr(client)
    assert "user@example.com" not in repr(client)


@pytest.mark.parametrize(
    ("status", "payload"),
    [(401, {"valid": False}), (200, {"valid": False})],
)
async def test_bad_password(
    client: GlowmarktClient,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    payload: dict[str, Any],
) -> None:
    aioclient_mock.post(f"{BASE}/auth", status=status, json=payload)
    with pytest.raises(GlowmarktAuthError):
        await client.authenticate()


async def test_data_call_logs_in_first_and_sends_token(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok("abc"))
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/last-time", json=load_fixture("last_time.json"))
    await client.get_last_time(ELEC)
    ((_, headers),) = calls(aioclient_mock, "GET", "/last-time")
    assert headers["token"] == "abc"


async def test_token_near_expiry_is_renewed(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    soon = int((datetime.now(UTC) + timedelta(hours=1)).timestamp())
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok("old", soon))
    aioclient_mock.get(f"{BASE}/auth/newToken", json=auth_ok("new"))
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/last-time", json=load_fixture("last_time.json"))
    await client.authenticate()
    await client.get_last_time(ELEC)
    ((_, headers),) = calls(aioclient_mock, "GET", "/last-time")
    assert headers["token"] == "new"


async def test_expired_token_mid_session_logs_in_again(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    sequence(aioclient_mock, "post", f"{BASE}/auth", {"json": auth_ok("a")}, {"json": auth_ok("b")})
    sequence(
        aioclient_mock,
        "get",
        f"{BASE}/resource/{ELEC}/last-time",
        {"status": 401, "json": load_fixture("error_401.json")},
        {"json": load_fixture("last_time.json")},
    )
    assert await client.get_last_time(ELEC) == datetime.fromtimestamp(1793845800, UTC)


async def test_401_after_fresh_login_means_consent_lapsed(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """The old-house resources behave like this: login fine, data 401."""
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(
        f"{BASE}/resource/{ELEC}/last-time",
        status=401,
        json=load_fixture("error_401.json"),
    )
    with pytest.raises(GlowmarktConsentError):
        await client.get_last_time(ELEC)


async def test_password_changed_mid_session(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    sequence(
        aioclient_mock,
        "post",
        f"{BASE}/auth",
        {"json": auth_ok()},
        {"status": 401, "json": {"valid": False}},
    )
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/last-time", status=401)
    with pytest.raises(GlowmarktAuthError):
        await client.get_last_time(ELEC)


# ---------------------------------------------------------------- transport


@pytest.mark.parametrize("status", [429, 403, 404])
async def test_other_4xx_is_a_request_error_and_not_retried(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker, status: int
) -> None:
    """Asking again at once won't help, and after a 429 it makes things worse."""
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/last-time", status=status)
    with pytest.raises(GlowmarktRequestError, match=f"HTTP {status}"):
        await client.get_last_time(ELEC)
    gets = [call for call in aioclient_mock.mock_calls if call[0] == "GET"]
    assert len(gets) == 1


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_server_errors(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker, status: int
) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/last-time", status=status)
    with pytest.raises(GlowmarktConnectionError):
        await client.get_last_time(ELEC)


async def test_slow_reply_is_retried(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """One timeout or server error doesn't fail the request: it is tried again."""
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    calls = 0

    async def side_effect(meth: str, req_url: URL, _data: Any) -> AiohttpClientMockResponse:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TimeoutError
        if calls == 2:
            return AiohttpClientMockResponse(meth, req_url, status=502)
        return AiohttpClientMockResponse(meth, req_url, json=load_fixture("last_time.json"))

    aioclient_mock.get(f"{BASE}/resource/{ELEC}/last-time", side_effect=side_effect)
    assert await client.get_last_time(ELEC) is not None
    assert calls == 3


@pytest.mark.parametrize("exc", [TimeoutError(), aiohttp.ClientConnectionError()])
async def test_network_errors(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker, exc: Exception
) -> None:
    aioclient_mock.post(f"{BASE}/auth", exc=exc)
    with pytest.raises(GlowmarktConnectionError):
        await client.authenticate()


async def test_non_json_response(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/last-time", text="<html>oops</html>")
    with pytest.raises(GlowmarktConnectionError):
        await client.get_last_time(ELEC)


# ---------------------------------------------------------------- discovery


async def test_virtual_entities_and_resources(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(f"{BASE}/virtualentity", json=load_fixture("virtualentity.json"))
    aioclient_mock.get(
        re.compile(rf"^{re.escape(BASE)}/virtualentity/[^/]+/resources$"),
        json=load_fixture("virtualentity_resources.json"),
    )
    entities = await client.get_virtual_entities()

    assert [e.name for e in entities] == ["DCC Sourced", "DCC Sourced (old)"]
    classifiers = {r.classifier for r in entities[0].resources}
    assert classifiers == {
        "electricity.consumption",
        "electricity.consumption.cost",
        "gas.consumption",
        "gas.consumption.cost",
    }
    units = {r.classifier: r.base_unit for r in entities[0].resources}
    assert units["electricity.consumption.cost"] == "pence"


# ------------------------------------------------------------------ readings


async def test_half_hourly_readings(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(READINGS, json=load_fixture("readings_elec_pt30m.json"))
    start = datetime(2026, 11, 3, 10, tzinfo=UTC)
    readings = await client.get_readings(ELEC, start, start + timedelta(days=2))

    ((url, _),) = calls(aioclient_mock, "GET", "/readings")
    query = url.query
    assert query["offset"] == "0"
    assert query["nulls"] == "1"
    assert query["function"] == "sum"
    assert query["period"] == "PT30M"
    assert query["from"] == "2026-11-03T10:00:00"
    assert query["to"] == "2026-11-05T10:00:00"

    assert readings[0].start == start
    assert all(r.start.tzinfo is UTC for r in readings)
    steps = {(b.start - a.start) for a, b in itertools.pairwise(readings)}
    assert steps == {timedelta(minutes=30)}
    # Half hours that have not arrived yet come back as None, not 0.
    assert readings[-1].value is None
    assert any(r.value is None for r in readings)
    assert readings[26].value == pytest.approx(5.312)


async def test_cost_readings_return_zero_not_none(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """Cost resources report 0 for missing slots; the client passes that through."""
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(READINGS, json=load_fixture("readings_elec_cost_pt30m.json"))
    start = datetime(2026, 11, 3, 10, tzinfo=UTC)
    readings = await client.get_readings(ELEC_COST, start, start + timedelta(days=2))
    assert readings[-1].value == 0
    assert all(r.value is not None for r in readings)


async def test_readings_across_clock_change(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """25 Oct 2026: with offset=0 the UTC series has no gap or repeat."""
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(READINGS, json=load_fixture("readings_elec_clock_change.json"))
    start = datetime(2026, 10, 24, 22, tzinfo=UTC)
    readings = await client.get_readings(ELEC, start, datetime(2026, 10, 25, 4, tzinfo=UTC))
    assert len(readings) == 13
    starts = [r.start for r in readings]
    assert starts == [start + timedelta(minutes=30 * i) for i in range(13)]


async def test_local_times_are_converted_to_utc(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    from zoneinfo import ZoneInfo

    london = ZoneInfo("Europe/London")
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(READINGS, json={"data": []})
    await client.get_readings(
        ELEC,
        datetime(2026, 7, 1, 0, 0, tzinfo=london),
        datetime(2026, 7, 1, 23, 59, 59, tzinfo=london),
    )
    ((url, _),) = calls(aioclient_mock, "GET", "/readings")
    assert url.query["from"] == "2026-06-30T23:00:00"


async def test_naive_datetimes_rejected(client: GlowmarktClient) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        await client.get_readings(ELEC, datetime(2026, 1, 1), datetime(2026, 1, 2))


async def test_window_too_long_is_caught_before_calling(client: GlowmarktClient) -> None:
    start = datetime(2026, 10, 1, tzinfo=UTC)
    with pytest.raises(ValueError, match="Window longer"):
        await client.get_readings(ELEC, start, start + timedelta(days=11))


async def test_server_400_is_a_request_error(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(READINGS, status=400, json=load_fixture("error_window_too_long.json"))
    start = datetime(2026, 10, 1, tzinfo=UTC)
    with pytest.raises(GlowmarktRequestError, match="query limit exceeded"):
        await client.get_readings(ELEC, start, start + timedelta(days=1))


async def test_chunked_readings_split_into_ten_day_windows(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(READINGS, json={"data": [[1, 1.0]]})
    start = datetime(2026, 5, 13, tzinfo=UTC)
    end = start + timedelta(days=25)
    readings = await client.get_readings_chunked(ELEC, start, end, pause=0)

    windows = [
        (url.query["from"], url.query["to"]) for url, _ in calls(aioclient_mock, "GET", "/readings")
    ]
    assert windows == [
        ("2026-05-13T00:00:00", "2026-05-22T23:59:59"),
        ("2026-05-23T00:00:00", "2026-06-01T23:59:59"),
        ("2026-06-02T00:00:00", "2026-06-07T00:00:00"),
    ]
    assert len(readings) == 3


# ----------------------------------------------------------- other endpoints


async def test_first_and_last_time(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/first-time", json=load_fixture("first_time.json"))
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/last-time", json=load_fixture("last_time.json"))
    first = await client.get_first_time(ELEC)
    last = await client.get_last_time(ELEC)
    assert first == datetime(2026, 5, 13, 10, tzinfo=UTC)
    assert last is not None
    assert first is not None
    assert last > first


async def test_tariff(client: GlowmarktClient, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(
        f"{BASE}/resource/{ELEC_COST}/tariff", json=load_fixture("tariff_elec_cost.json")
    )
    tariff = await client.get_tariff(ELEC_COST)
    assert tariff is not None
    assert tariff.standing_charge == pytest.approx(52.5)
    assert tariff.rate == pytest.approx(7.5)


async def test_time_of_use_tariff(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """A two-rate tariff set in the Bright app: rates by time, on the UTC clock."""
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    tou = load_fixture("tariff_list_elec_cost.json")["data"][0]
    body = {"data": [{"from": "2026-07-01 00:00:00", "type": "tou", "plan": tou["plan"]}]}
    aioclient_mock.get(f"{BASE}/resource/{ELEC_COST}/tariff", json=body)
    tariff = await client.get_tariff(ELEC_COST)
    assert tariff is not None
    assert tariff.standing_charge == pytest.approx(56.76)
    assert len(tariff.windows) == 3
    assert tariff.rate_at(datetime(2026, 7, 1, 2, tzinfo=UTC)) == pytest.approx(6.99)
    assert tariff.rate_at(datetime(2026, 7, 1, 12, tzinfo=UTC)) == pytest.approx(28.62)
    assert tariff.rate_at(datetime(2026, 7, 1, 23, 30, tzinfo=UTC)) == pytest.approx(6.99)
    # Windows that run past midnight are understood too.
    assert RateWindow(time(23), time(6), 5.0).contains(time(1))
    assert not RateWindow(time(23), time(6), 5.0).contains(time(12))


async def test_tariff_empty(client: GlowmarktClient, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/tariff", json={"data": []})
    assert await client.get_tariff(ELEC) is None


async def test_catchup(client: GlowmarktClient, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(f"{BASE}/resource/{ELEC}/catchup", json=load_fixture("catchup.json"))
    assert await client.catchup(ELEC) is True


async def test_consents_leave_out_meter_numbers(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(
        f"{BASE}/user/verification/status", json=load_fixture("verification_status.json")
    )
    consents = await client.get_consents()
    assert [c.kind for c in consents] == ["mpan", "mpan", "mprn"]
    assert consents[1].verified is True
    assert consents[1].valid_until == datetime(2027, 11, 14, 23, 59, 59, tzinfo=UTC)
    assert not any("mpxn" in repr(c) or "MPXN" in repr(c) for c in consents)


async def test_standing_charge_history(
    client: GlowmarktClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/auth", json=auth_ok())
    aioclient_mock.get(
        f"{BASE}/resource/{ELEC_COST}/tariff-list", json=load_fixture("tariff_list_elec_cost.json")
    )
    history = await client.get_standing_charge_history(ELEC_COST)
    assert history == [
        (date(2026, 7, 1), 56.76),
        (date(2026, 10, 12), 55.5),
        (date(2026, 10, 20), 52.5),
    ]
