"""Async client for the Hildebrand Glowmarkt (Bright) API.

Only read-only endpoints are used. Every endpoint here is in Glowmarkt's
official Swagger specs (resourcesys, vesys, usersys) and was checked against a
real account on 5 November 2026.

Things the API does that shape this client:

* Readings are requested in UTC with ``offset=0``. The ``offset`` parameter is
  a fixed shift that also moves the returned timestamps, so it is wrong across
  clock changes. Callers bucket into local days themselves.
* ``to`` is inclusive.
* ``nulls=1`` makes missing half hours come back as ``None`` for usage. Cost
  resources still return ``0`` for missing slots, so a cost of 0 is not proof
  of zero cost.
* Each aggregation period has a maximum window (10 days for half-hourly);
  :meth:`GlowmarktClient.get_readings_chunked` splits longer ranges.
* Identical queries can return a cached answer, so a poll should end its
  window at "now" rather than repeat an earlier window.
* A 401 on a data call with a freshly issued token means the meter's data
  consent has lapsed, not that the password is wrong.

Nothing in this module logs the token, password, or meter point numbers.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import aiohttp

from .const import API_BASE_URL, BRIGHT_APPLICATION_ID, MAX_WINDOW

_LOGGER = logging.getLogger(__name__)

DEFAULT_TIMEOUT = aiohttp.ClientTimeout(total=30)
# Seconds to wait before each retry of a GET that timed out or got a server
# error. One slow reply shouldn't throw away a whole history fetch.
RETRY_DELAYS: tuple[float, ...] = (2.0, 5.0)
# Renew the token when it has less than this left to run.
TOKEN_RENEW_MARGIN = timedelta(days=1)
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"


class GlowmarktError(Exception):
    """Base class for all errors from this client."""


class GlowmarktAuthError(GlowmarktError):
    """The username or password was rejected."""


class GlowmarktConsentError(GlowmarktError):
    """Data was refused although login works: meter consent has probably lapsed."""


class GlowmarktConnectionError(GlowmarktError):
    """The API could not be reached, timed out, or had a server error."""


class GlowmarktRequestError(GlowmarktError):
    """The API rejected the request itself (HTTP 400), e.g. a window too long."""


@dataclass(frozen=True, slots=True)
class Resource:
    """One data stream, e.g. electricity usage or gas cost."""

    resource_id: str
    name: str
    classifier: str
    base_unit: str


@dataclass(frozen=True, slots=True)
class VirtualEntity:
    """A group of resources, normally one property ("DCC Sourced")."""

    ve_id: str
    name: str
    resources: tuple[Resource, ...] = ()


@dataclass(frozen=True, slots=True)
class Reading:
    """One aggregated reading. ``start`` is the UTC start of the period."""

    start: datetime
    value: float | None


@dataclass(frozen=True, slots=True)
class RateWindow:
    """A time-of-use rate (pence/kWh) between two clock times, end exclusive.

    ``end <= start`` means the window runs past midnight ("23:00-00:00").
    """

    start: time
    end: time
    rate: float

    def contains(self, clock: time) -> bool:
        if self.start < self.end:
            return self.start <= clock < self.end
        return clock >= self.start or clock < self.end


def _parse_window(text: Any) -> tuple[time, time] | None:
    if not isinstance(text, str) or "-" not in text:
        return None
    first, _, second = text.partition("-")
    try:
        return time.fromisoformat(first.strip()), time.fromisoformat(second.strip())
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class Tariff:
    """The tariff Glowmarkt says it is applying to a resource.

    Rates are in pence. ``rates`` holds one entry per tier; a flat tariff has
    a single tier. This is shown for diagnosis only: on DCC accounts it is
    often wrong for time-of-use tariffs.
    """

    valid_from: datetime | None
    standing_charge: float | None
    rates: tuple[float, ...]
    plan_type: str | None
    raw: Mapping[str, Any] = field(repr=False, compare=False, hash=False)
    windows: tuple[RateWindow, ...] = ()

    def rate_at(self, when: datetime) -> float | None:
        """Pence per kWh Glowmarkt would apply at ``when``.

        Time-of-use windows are matched on the UTC clock: that is how
        Glowmarkt applied them in 2026 (an hour out during BST).
        """
        clock = when.astimezone(UTC).time()
        for window in self.windows:
            if window.contains(clock):
                return window.rate
        return self.rates[0] if self.rates else None


@dataclass(frozen=True, slots=True)
class Consent:
    """How long Glowmarkt may read one meter point. The MPAN/MPRN is left out."""

    kind: str  # "mpan" (electricity) or "mprn" (gas)
    verified: bool
    valid_until: datetime | None


def _parse_iso(value: Any) -> datetime | None:
    """Parse the ISO and space-separated timestamps the API uses, as UTC."""
    if not isinstance(value, str) or not value:
        return None
    text = value.strip().replace(" ", "T").replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("datetimes passed to the Glowmarkt client must be timezone-aware")
    return value.astimezone(UTC)


def _parse_resource(item: Mapping[str, Any]) -> Resource | None:
    resource_id = item.get("resourceId")
    classifier = item.get("classifier")
    if not resource_id or not classifier:
        return None
    return Resource(
        resource_id=str(resource_id),
        name=str(item.get("name", "")),
        classifier=str(classifier),
        base_unit=str(item.get("baseUnit", "")),
    )


class GlowmarktClient:
    """Minimal async client for the Glowmarkt API.

    The caller owns the :class:`aiohttp.ClientSession` (in Home Assistant, the
    shared session from ``async_get_clientsession``).
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        *,
        base_url: str = API_BASE_URL,
        application_id: str = BRIGHT_APPLICATION_ID,
        timeout: aiohttp.ClientTimeout = DEFAULT_TIMEOUT,
    ) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._base_url = base_url.rstrip("/")
        self._application_id = application_id
        self._timeout = timeout
        self._token: str | None = None
        self._token_expires: datetime | None = None
        self._account_id: str | None = None
        self._auth_lock = asyncio.Lock()

    def __repr__(self) -> str:  # never show credentials
        return f"<GlowmarktClient base_url={self._base_url!r}>"

    @property
    def account_id(self) -> str | None:
        """The Glowmarkt account ID, known after the first login."""
        return self._account_id

    @property
    def token_expires(self) -> datetime | None:
        """When the current token expires, if logged in."""
        return self._token_expires

    # ------------------------------------------------------------------ auth

    async def authenticate(self) -> None:
        """Log in with username and password and keep the token in memory."""
        data = await self._raw_request(
            "POST",
            "/auth",
            json={"username": self._username, "password": self._password},
            auth=False,
        )
        self._store_token(data)

    async def _renew_token(self) -> None:
        """Swap the current token for a fresh one, or log in again."""
        if self._token is not None:
            try:
                data = await self._raw_request("GET", "/auth/newToken", auth=True)
                self._store_token(data)
                return
            except (GlowmarktAuthError, GlowmarktRequestError):
                _LOGGER.debug("Token renewal refused; logging in again")
        await self.authenticate()

    def _store_token(self, data: Any) -> None:
        if not isinstance(data, Mapping) or not data.get("valid") or not data.get("token"):
            self._token = None
            raise GlowmarktAuthError("Glowmarkt rejected the login")
        self._token = str(data["token"])
        if data.get("accountId"):
            self._account_id = str(data["accountId"])
        exp = data.get("exp")
        self._token_expires = (
            datetime.fromtimestamp(int(exp), UTC) if isinstance(exp, int | float) else None
        )

    async def _ensure_token(self) -> None:
        async with self._auth_lock:
            if self._token is None:
                await self.authenticate()
            elif self._token_expires is not None and (
                self._token_expires - datetime.now(UTC) < TOKEN_RENEW_MARGIN
            ):
                await self._renew_token()

    # ------------------------------------------------------------- transport

    async def _raw_request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        json: Any = None,
        auth: bool = True,
    ) -> Any:
        headers = {
            "applicationId": self._application_id,
            "Content-Type": "application/json",
        }
        if auth and self._token:
            headers["token"] = self._token
        url = f"{self._base_url}{path}"
        try:
            async with self._session.request(
                method,
                url,
                params=params,
                json=json,
                headers=headers,
                timeout=self._timeout,
            ) as resp:
                status = resp.status
                try:
                    body: Any = await resp.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError):
                    body = None
        except TimeoutError as err:
            raise GlowmarktConnectionError("Timed out talking to Glowmarkt") from err
        except aiohttp.ClientError as err:
            raise GlowmarktConnectionError(
                f"Could not reach Glowmarkt: {type(err).__name__}"
            ) from err

        if status == 401:
            raise GlowmarktAuthError("Glowmarkt returned 401")
        if status == 400:
            detail = body.get("error") if isinstance(body, Mapping) else None
            raise GlowmarktRequestError(f"Glowmarkt rejected the request: {detail or 'HTTP 400'}")
        if status >= 400:
            raise GlowmarktConnectionError(f"Glowmarkt returned HTTP {status}")
        if body is None:
            raise GlowmarktConnectionError("Glowmarkt returned a response that was not JSON")
        return body

    async def _get(self, path: str, params: Mapping[str, str] | None = None) -> Any:
        """GET with automatic login and one re-login on 401.

        If the request still gets 401 straight after a successful login, the
        password is fine but the data is refused, which means consent for that
        meter has lapsed.
        """
        await self._ensure_token()
        try:
            return await self._get_with_retry(path, params)
        except GlowmarktAuthError:
            pass
        async with self._auth_lock:
            await self.authenticate()  # raises GlowmarktAuthError if the password is wrong
        try:
            return await self._get_with_retry(path, params)
        except GlowmarktAuthError as err:
            raise GlowmarktConsentError(
                "Glowmarkt refused the data although login works; "
                "the meter's data consent may have expired"
            ) from err

    async def _get_with_retry(self, path: str, params: Mapping[str, str] | None) -> Any:
        """GET, retrying a timeout or server error a couple of times."""
        for delay in RETRY_DELAYS:
            try:
                return await self._raw_request("GET", path, params=params)
            except GlowmarktConnectionError as err:
                _LOGGER.debug("Retrying %s in %ss: %s", path, delay, err)
                await asyncio.sleep(delay)
        return await self._raw_request("GET", path, params=params)

    # ------------------------------------------------------------- discovery

    async def get_virtual_entities(self) -> list[VirtualEntity]:
        """List virtual entities with their resources (classifiers included)."""
        entities = await self._get("/virtualentity")
        if not isinstance(entities, list):
            raise GlowmarktConnectionError("Unexpected virtual entity response")
        result: list[VirtualEntity] = []
        for entity in entities:
            if not isinstance(entity, Mapping) or not entity.get("veId"):
                continue
            ve_id = str(entity["veId"])
            detail = await self._get(f"/virtualentity/{ve_id}/resources")
            raw_resources = detail.get("resources", []) if isinstance(detail, Mapping) else []
            resources = tuple(
                r
                for r in (
                    _parse_resource(item) for item in raw_resources if isinstance(item, Mapping)
                )
                if r is not None
            )
            result.append(
                VirtualEntity(ve_id=ve_id, name=str(entity.get("name", "")), resources=resources)
            )
        return result

    # -------------------------------------------------------------- readings

    async def get_readings(
        self,
        resource_id: str,
        start: datetime,
        end: datetime,
        period: str = "PT30M",
    ) -> list[Reading]:
        """Fetch readings from ``start`` to ``end`` (inclusive) in one request.

        Both datetimes must be timezone-aware. The window must fit the period's
        limit; use :meth:`get_readings_chunked` for longer ranges.
        """
        if period not in MAX_WINDOW:
            raise ValueError(f"Unsupported period {period!r}")
        start_utc, end_utc = _to_utc(start), _to_utc(end)
        if end_utc < start_utc:
            raise ValueError("end is before start")
        if end_utc - start_utc > MAX_WINDOW[period]:
            raise ValueError(f"Window longer than {MAX_WINDOW[period]} for {period}")
        params = {
            "period": period,
            "function": "sum",
            "from": start_utc.strftime(_TIME_FORMAT),
            "to": end_utc.strftime(_TIME_FORMAT),
            "offset": "0",
            "nulls": "1",
        }
        body = await self._get(f"/resource/{resource_id}/readings", params)
        data = body.get("data") if isinstance(body, Mapping) else None
        if not isinstance(data, list):
            raise GlowmarktConnectionError("Unexpected readings response")
        readings: list[Reading] = []
        for row in data:
            if not isinstance(row, list | tuple) or len(row) < 2:
                continue
            ts, value = row[0], row[1]
            if not isinstance(ts, int | float):
                continue
            readings.append(
                Reading(
                    start=datetime.fromtimestamp(int(ts), UTC),
                    value=float(value) if isinstance(value, int | float) else None,
                )
            )
        return readings

    async def get_readings_chunked(
        self,
        resource_id: str,
        start: datetime,
        end: datetime,
        period: str = "PT30M",
        *,
        pause: float = 1.0,
    ) -> list[Reading]:
        """Fetch a long range as several requests, oldest first.

        Chunks do not overlap: each one ends one second before the next
        starts, because ``to`` is inclusive. ``pause`` seconds are waited
        between requests to stay gentle on the API.
        """
        if period not in MAX_WINDOW:
            raise ValueError(f"Unsupported period {period!r}")
        start_utc, end_utc = _to_utc(start), _to_utc(end)
        step = MAX_WINDOW[period]
        readings: list[Reading] = []
        chunk_start = start_utc
        first = True
        while chunk_start <= end_utc:
            chunk_end = min(chunk_start + step - timedelta(seconds=1), end_utc)
            if not first and pause:
                await asyncio.sleep(pause)
            first = False
            readings.extend(await self.get_readings(resource_id, chunk_start, chunk_end, period))
            chunk_start = chunk_end + timedelta(seconds=1)
        return readings

    async def get_first_time(self, resource_id: str) -> datetime | None:
        """UTC time of the oldest reading Glowmarkt holds for a resource."""
        return await self._get_time(resource_id, "first-time", "firstTs")

    async def get_last_time(self, resource_id: str) -> datetime | None:
        """UTC time of the newest reading Glowmarkt holds for a resource."""
        return await self._get_time(resource_id, "last-time", "lastTs")

    async def _get_time(self, resource_id: str, endpoint: str, key: str) -> datetime | None:
        body = await self._get(f"/resource/{resource_id}/{endpoint}")
        data = body.get("data") if isinstance(body, Mapping) else None
        ts = data.get(key) if isinstance(data, Mapping) else None
        return datetime.fromtimestamp(int(ts), UTC) if isinstance(ts, int | float) else None

    # -------------------------------------------------------- tariff and misc

    async def get_tariff(self, resource_id: str) -> Tariff | None:
        """The tariff Glowmarkt is currently applying to a resource."""
        body = await self._get(f"/resource/{resource_id}/tariff")
        data = body.get("data") if isinstance(body, Mapping) else None
        if not isinstance(data, list) or not data or not isinstance(data[0], Mapping):
            return None
        entry: Mapping[str, Any] = data[0]
        standing: float | None = None
        rates: list[float] = []
        windows: list[RateWindow] = []
        structure = entry.get("structure") or entry.get("plan") or []
        if isinstance(structure, list) and structure and isinstance(structure[0], Mapping):
            for detail in structure[0].get("planDetail", []):
                if not isinstance(detail, Mapping):
                    continue
                if isinstance(detail.get("standing"), int | float):
                    standing = float(detail["standing"])
                window = _parse_window(detail.get("time"))
                tou = detail.get("tourate")
                if window is not None and isinstance(tou, int | float):
                    windows.append(RateWindow(window[0], window[1], float(tou)))
                    continue
                rate = detail.get("rate", tou)
                if isinstance(rate, int | float):
                    rates.append(float(rate))
        current = entry.get("currentRates")
        if isinstance(current, Mapping):
            if standing is None and isinstance(current.get("standingCharge"), int | float):
                standing = float(current["standingCharge"])
            if not rates and isinstance(current.get("rate"), int | float):
                rates.append(float(current["rate"]))
        return Tariff(
            valid_from=_parse_iso(entry.get("from")),
            standing_charge=standing,
            rates=tuple(rates),
            plan_type=str(entry["type"]) if entry.get("type") else None,
            raw=entry,
            windows=tuple(windows),
        )

    async def get_standing_charge_history(self, resource_id: str) -> list[tuple[date, float]]:
        """Standing charges (pence per day) Glowmarkt has applied, oldest first.

        From ``tariff-list``, which only cost resources have. Each entry is the
        date it took effect and the standing charge. Entries without a standing
        charge are skipped.
        """
        body = await self._get(f"/resource/{resource_id}/tariff-list")
        data = body.get("data") if isinstance(body, Mapping) else None
        if not isinstance(data, list):
            return []
        history: dict[date, float] = {}
        for entry in data:
            if not isinstance(entry, Mapping):
                continue
            effective = _parse_iso(entry.get("effectiveDate"))
            plans = entry.get("plan")
            if effective is None or not isinstance(plans, list) or not plans:
                continue
            details = plans[0].get("planDetail", []) if isinstance(plans[0], Mapping) else []
            for detail in details:
                if isinstance(detail, Mapping) and isinstance(detail.get("standing"), int | float):
                    history[effective.date()] = float(detail["standing"])
                    break
        return sorted(history.items())

    async def catchup(self, resource_id: str) -> bool:
        """Ask Glowmarkt to fetch the latest data from the DCC.

        Glowmarkt's guide says to call this at most once per half hour, with a
        random delay. It returns at once; any new data turns up later.
        """
        body = await self._get(f"/resource/{resource_id}/catchup")
        data = body.get("data") if isinstance(body, Mapping) else None
        return bool(isinstance(data, Mapping) and data.get("valid"))

    async def get_consents(self) -> list[Consent]:
        """How long Glowmarkt may read each meter point (MPAN/MPRN left out)."""
        body = await self._get("/user/verification/status")
        items = body.get("meterPointVerification") if isinstance(body, Mapping) else None
        if not isinstance(items, list):
            return []
        return [
            Consent(
                kind=str(item.get("mpxnKey", "")),
                verified=bool(item.get("isVerified")),
                valid_until=_parse_iso(item.get("isValidUntil")),
            )
            for item in items
            if isinstance(item, Mapping)
        ]
