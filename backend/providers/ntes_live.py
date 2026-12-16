"""Defensive NTES live delay and exceptions wrapper implementing DelayProvider.

Supports recorded/live JSON and HTML responses from enquiry.indianrail.gov.in/mntes/
as well as ntes-client==0.1.3 for train exceptions, with short timeouts, exponential
backoff + jitter, hard request rate cap, optional robots.txt enforcement, and a
per-station TTL cache. Never raises raw exceptions.
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import httpx

from backend.core.types import (
    IST,
    UTC,
    DelayReading,
    ExceptionRecord,
    ExceptionsResult,
    ExceptionType,
)

LOGGER = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://enquiry.indianrail.gov.in/mntes/"
DEFAULT_USER_AGENT = "FogModeHackathonBot/0.1 (passenger-delay-research; polite-rate-limit)"
NO_EXCEPTIONAL_DETAILS_MARKER = "No Exceptional Details"


@dataclass(frozen=True)
class NTESConfig:
    """Configuration for NTESLiveProvider."""

    base_url: str = DEFAULT_BASE_URL
    user_agent: str = DEFAULT_USER_AGENT
    timeout_sec: float = 5.0
    max_retries: int = 2
    backoff_base_sec: float = 0.5
    cache_ttl_sec: int = 120
    stale_after_sec: int = 1800
    max_requests_per_min: int = 12
    min_interval_sec: float = 1.0
    respect_robots: bool = True


class _StationTableParser(HTMLParser):
    """Minimal stdlib HTML table extractor for NTES station/train status HTML."""

    def __init__(self) -> None:
        super().__init__()
        self._in_tr = False
        self._in_cell = False
        self._current_cell: list[str] = []
        self._current_row: list[str] = []
        self.rows: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        if tag_l == "tr":
            self._in_tr = True
            self._current_row = []
        elif tag_l in ("td", "th") and self._in_tr:
            self._in_cell = True
            self._current_cell = []

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._current_cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in ("td", "th") and self._in_cell:
            self._current_row.append(" ".join("".join(self._current_cell).split()))
            self._in_cell = False
        elif tag_l == "tr" and self._in_tr:
            if any(cell for cell in self._current_row):
                self.rows.append(self._current_row)
            self._in_tr = False


def _utc_now_iso(now_ts: float) -> str:
    return datetime.fromtimestamp(now_ts, tz=UTC).isoformat()


def _parse_iso_ts(value: str | None, default_tz: Any = IST) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in ("-", "--", "N/A", "NA"):
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=default_tz)
        else:
            dt = dt.astimezone(default_tz)
        return dt.isoformat()
    except ValueError:
        return None


def _parse_exception_date(raw_date: Any) -> str | None:
    if raw_date is None:
        return None
    text = str(raw_date).strip()
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _normalize_exception_type(raw_type: Any) -> ExceptionType:
    text = str(raw_type or "").strip().upper().replace(" ", "_")
    if "PARTIAL" in text:
        return "PARTIAL_CANCELLED"
    if "CANCEL" in text:
        return "CANCELLED"
    if "DIVERT" in text:
        return "DIVERTED"
    if "RESCHED" in text:
        return "RESCHEDULED"
    return "OTHER"


def _combine_hhmm(service_date_str: str, hhmm: str | None) -> str | None:
    if hhmm is None:
        return None
    text = str(hhmm).strip()
    if not text or text in ("-", "--", "SRC", "DST", "N/A"):
        return None
    if "T" in text:
        return _parse_iso_ts(text, default_tz=IST)
    m = re.match(r"^(\d{1,2}):(\d{2})(?:\s*\+(\d+)d)?$", text)
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    day_add = int(m.group(3)) if m.group(3) else 0
    if hour > 23 or minute > 59:
        return None
    base_d = date.fromisoformat(service_date_str) + timedelta(days=day_add)
    return datetime(base_d.year, base_d.month, base_d.day, hour, minute, tzinfo=IST).isoformat()


def _parse_delay_int(raw: Any) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw
    text = str(raw).strip().lower()
    if not text or text in ("-", "--", "n/a", "unknown"):
        return None
    if text in ("on time", "rt", "right time", "0"):
        return 0
    m = re.search(r"(-?\d+)\s*(?:min|m)?", text)
    return int(m.group(1)) if m else None


def _try_default_ntes_client() -> Any | None:
    try:
        from ntes import NTESClient  # type: ignore[import-not-found]

        return NTESClient()
    except Exception:
        return None


class NTESLiveProvider:
    """Live NTES DelayProvider + exceptions wrapper with caching and rate limiting."""

    def __init__(
        self,
        config: NTESConfig = NTESConfig(),
        *,
        client: httpx.Client | None = None,
        ntes_client: Any | None = None,
        clock: Callable[[], float] = time.time,
        sleeper: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
    ) -> None:
        self._config = config
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=config.base_url,
            timeout=httpx.Timeout(config.timeout_sec),
            headers={"User-Agent": config.user_agent},
            follow_redirects=True,
        )
        # Only auto-create NTESClient when caller didn't inject a mock httpx client.
        self._ntes_client = (
            ntes_client
            if ntes_client is not None
            else (None if client is not None else _try_default_ntes_client())
        )
        self._clock = clock
        self._sleeper = sleeper
        self._rng = rng
        self._lock = threading.Lock()
        self._request_times: deque[float] = deque()
        self._last_request_at: float | None = None
        self._train_cache: dict[tuple[str, str, str], tuple[float, DelayReading]] = {}
        self._board_cache: dict[tuple[str, int], tuple[float, list[DelayReading]]] = {}
        self._exceptions_cache: dict[str, tuple[float, ExceptionsResult]] = {}
        self._robots_checked = False
        self._robots_parser: RobotFileParser | None = None

    def close(self) -> None:
        """Close owned httpx client if created by this provider."""
        if self._owns_client:
            self._client.close()

    def get_delay(
        self, train_no: str, station_code: str, service_date: date
    ) -> DelayReading:
        t_no = str(train_no).strip()
        st_code = station_code.strip().upper()
        s_date = service_date.isoformat()
        now_ts = self._clock()
        cache_key = (t_no, st_code, s_date)

        with self._lock:
            cached = self._train_cache.get(cache_key)
            if cached and (now_ts - cached[0]) < self._config.cache_ttl_sec:
                return cached[1]

        fetched_at = _utc_now_iso(now_ts)

        if not t_no or not st_code:
            return self._error_reading(
                t_no, st_code, s_date, fetched_at, "ERROR", "Empty train_no or station_code"
            )

        if self._config.respect_robots and not self._is_allowed_by_robots("q"):
            return self._error_reading(
                t_no, st_code, s_date, fetched_at, "ERROR", "Blocked by robots.txt policy"
            )

        resp, err = self._request_with_retry(
            "GET",
            "q",
            params={"opt": "TrainRunning", "trainNo": t_no, "station": st_code, "date": s_date},
        )
        fetch_ts = self._clock()
        fetched_at = _utc_now_iso(fetch_ts)

        if err is not None or resp is None:
            return self._error_reading(
                t_no, st_code, s_date, fetched_at, "ERROR", err or "Upstream request failed"
            )

        reading = self._parse_train_response(resp, t_no, st_code, s_date, fetched_at, fetch_ts)
        if reading.status in ("OK", "STALE", "MISSING"):
            with self._lock:
                self._train_cache[cache_key] = (fetch_ts, reading)
        return reading

    def get_station_board(
        self, station_code: str, hours: int = 2
    ) -> list[DelayReading]:
        st_code = station_code.strip().upper()
        now_ts = self._clock()
        cache_key = (st_code, hours)

        with self._lock:
            cached = self._board_cache.get(cache_key)
            if cached and (now_ts - cached[0]) < self._config.cache_ttl_sec:
                return list(cached[1])

        if not st_code or hours <= 0:
            return []

        if self._config.respect_robots and not self._is_allowed_by_robots("q"):
            LOGGER.warning("NTES get_station_board blocked by robots.txt for %s", st_code)
            return []

        resp, err = self._request_with_retry(
            "GET",
            "q",
            params={"opt": "StationBoard", "station": st_code, "hours": str(hours)},
        )
        fetch_ts = self._clock()
        fetched_at = _utc_now_iso(fetch_ts)

        if err is not None or resp is None:
            LOGGER.warning("NTES get_station_board(%s) failed: %s", st_code, err)
            return []

        readings = self._parse_board_response(resp, st_code, fetched_at, fetch_ts)
        with self._lock:
            self._board_cache[cache_key] = (fetch_ts, list(readings))
        return readings

    def exceptions(self, train_no: str) -> ExceptionsResult:
        """Fetch announced cancellations, diversions, and reschedules for `train_no`.

        Handles ntes-client==0.1.3 quirk where 'No Exceptional Details found for
        train <no> !!!' raises an NTESError: treats it as OK with empty records
        without logging an error.
        """
        t_no = str(train_no).strip()
        now_ts = self._clock()
        checked_at = _utc_now_iso(now_ts)

        if not t_no:
            return ExceptionsResult(
                train_no=t_no,
                status="ERROR",
                outcome="ERROR",
                records=(),
                exceptions_checked_at=checked_at,
                detail="Empty train_no",
            )

        with self._lock:
            cached = self._exceptions_cache.get(t_no)
            if cached and (now_ts - cached[0]) < self._config.cache_ttl_sec:
                return cached[1]

        if self._ntes_client is not None:
            result = self._fetch_exceptions_via_ntes_client(t_no)
        else:
            result = self._fetch_exceptions_via_http(t_no)

        if result.status == "OK":
            with self._lock:
                self._exceptions_cache[t_no] = (self._clock(), result)
        return result

    def _fetch_exceptions_via_ntes_client(self, train_no: str) -> ExceptionsResult:
        try:
            with self._lock:
                self._throttle_locked()
            raw = self._ntes_client.exceptions(train_no)
        except Exception as exc:
            fetch_ts = self._clock()
            checked_at = _utc_now_iso(fetch_ts)
            msg = str(exc)
            if NO_EXCEPTIONAL_DETAILS_MARKER.lower() in msg.lower():
                LOGGER.debug("NTES reported no exceptions for train %s", train_no)
                return ExceptionsResult(
                    train_no=train_no,
                    status="OK",
                    outcome="NONE",
                    records=(),
                    exceptions_checked_at=checked_at,
                    detail="NONE (runs normally)",
                )
            LOGGER.warning("NTES exceptions(%s) failed: %s", train_no, msg)
            return ExceptionsResult(
                train_no=train_no,
                status="ERROR",
                outcome="ERROR",
                records=(),
                exceptions_checked_at=checked_at,
                detail=msg or exc.__class__.__name__,
            )

        fetch_ts = self._clock()
        checked_at = _utc_now_iso(fetch_ts)
        return self._parse_exceptions_payload(raw, train_no, checked_at)

    def _fetch_exceptions_via_http(self, train_no: str) -> ExceptionsResult:
        if self._config.respect_robots and not self._is_allowed_by_robots("q"):
            return ExceptionsResult(
                train_no=train_no,
                status="ERROR",
                outcome="ERROR",
                records=(),
                exceptions_checked_at=_utc_now_iso(self._clock()),
                detail="Blocked by robots.txt policy",
            )

        resp, err = self._request_with_retry(
            "GET", "q", params={"opt": "TrainExceptions", "trainNo": train_no}
        )
        fetch_ts = self._clock()
        checked_at = _utc_now_iso(fetch_ts)

        if err is not None or resp is None:
            return ExceptionsResult(
                train_no=train_no,
                status="ERROR",
                outcome="ERROR",
                records=(),
                exceptions_checked_at=checked_at,
                detail=err or "Upstream request failed",
            )

        body = resp.text.strip()
        if not body:
            return ExceptionsResult(
                train_no=train_no,
                status="ERROR",
                outcome="ERROR",
                records=(),
                exceptions_checked_at=checked_at,
                detail="Empty NTES exceptions response",
            )

        if NO_EXCEPTIONAL_DETAILS_MARKER.lower() in body.lower() and not body.startswith("{"):
            return ExceptionsResult(
                train_no=train_no,
                status="OK",
                outcome="NONE",
                records=(),
                exceptions_checked_at=checked_at,
                detail="NONE (runs normally)",
            )

        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            return ExceptionsResult(
                train_no=train_no,
                status="ERROR",
                outcome="ERROR",
                records=(),
                exceptions_checked_at=checked_at,
                detail=f"Garbled exceptions JSON: {exc}",
            )

        return self._parse_exceptions_payload(payload, train_no, checked_at)

    def _parse_exceptions_payload(
        self, payload: Any, train_no: str, checked_at: str
    ) -> ExceptionsResult:
        if isinstance(payload, dict):
            alert = str(payload.get("AlertMsg") or payload.get("message") or "")
            raw_list = payload.get("Exceptions")
            if raw_list is None:
                raw_list = payload.get("exceptions")
            if NO_EXCEPTIONAL_DETAILS_MARKER.lower() in alert.lower() and not raw_list:
                return ExceptionsResult(
                    train_no=train_no,
                    status="OK",
                    outcome="NONE",
                    records=(),
                    exceptions_checked_at=checked_at,
                    detail="NONE (runs normally)",
                )
            if raw_list is None and "Exceptions" not in payload and "exceptions" not in payload:
                return ExceptionsResult(
                    train_no=train_no,
                    status="ERROR",
                    outcome="ERROR",
                    records=(),
                    exceptions_checked_at=checked_at,
                    detail="Garbled exceptions payload: missing Exceptions key",
                )
            items = raw_list or []
        elif isinstance(payload, list):
            items = payload
        else:
            return ExceptionsResult(
                train_no=train_no,
                status="ERROR",
                outcome="ERROR",
                records=(),
                exceptions_checked_at=checked_at,
                detail="Unexpected exceptions payload type",
            )

        if not isinstance(items, list):
            return ExceptionsResult(
                train_no=train_no,
                status="ERROR",
                outcome="ERROR",
                records=(),
                exceptions_checked_at=checked_at,
                detail="Invalid Exceptions list type",
            )

        records: list[ExceptionRecord] = []
        for entry in items:
            if not isinstance(entry, dict):
                return ExceptionsResult(
                    train_no=train_no,
                    status="ERROR",
                    outcome="ERROR",
                    records=(),
                    exceptions_checked_at=checked_at,
                    detail="Malformed exception entry",
                )
            parsed_date = _parse_exception_date(
                entry.get("date") or entry.get("ExceptionDate") or entry.get("service_date")
            )
            if parsed_date is None:
                return ExceptionsResult(
                    train_no=train_no,
                    status="ERROR",
                    outcome="ERROR",
                    records=(),
                    exceptions_checked_at=checked_at,
                    detail="Exception entry missing valid date",
                )
            exc_type = _normalize_exception_type(
                entry.get("type") or entry.get("ExceptionType")
            )
            detail_text = str(
                entry.get("detail")
                or entry.get("Reason")
                or entry.get("ExceptionType")
                or exc_type
            )
            new_dep = _combine_hhmm(
                parsed_date, entry.get("new_dep") or entry.get("NewDeparture")
            )
            new_arr = _combine_hhmm(
                parsed_date, entry.get("new_arr") or entry.get("NewArrival")
            )
            announced_at = _parse_iso_ts(entry.get("announced_at"), default_tz=UTC)
            records.append(
                ExceptionRecord(
                    train_no=train_no,
                    date=parsed_date,
                    type=exc_type,
                    detail=detail_text,
                    new_dep=new_dep,
                    new_arr=new_arr,
                    announced_at=announced_at,
                    fetched_at=checked_at,
                )
            )

        if not records:
            return ExceptionsResult(
                train_no=train_no,
                status="OK",
                outcome="NONE",
                records=(),
                exceptions_checked_at=checked_at,
                detail="NONE (runs normally)",
            )

        return ExceptionsResult(
            train_no=train_no,
            status="OK",
            outcome="FOUND",
            records=tuple(records),
            exceptions_checked_at=checked_at,
            detail=f"{len(records)} exception(s) found",
        )

    def _is_allowed_by_robots(self, path: str) -> bool:
        with self._lock:
            if not self._robots_checked:
                self._robots_checked = True
                try:
                    robots_url = urljoin(self._config.base_url, "/robots.txt")
                    self._throttle_locked()
                    resp = self._client.get(robots_url)
                    if resp.status_code == 200 and resp.text.strip():
                        parser = RobotFileParser()
                        parser.parse(resp.text.splitlines())
                        self._robots_parser = parser
                except Exception as exc:
                    LOGGER.debug("Could not fetch robots.txt (%s); proceeding cautiously", exc)
                    self._robots_parser = None
            parser = self._robots_parser

        if parser is None:
            return True
        target = urljoin(self._config.base_url, path)
        return parser.can_fetch(self._config.user_agent, target)

    def _throttle_locked(self) -> None:
        now = self._clock()
        if self._last_request_at is not None:
            gap = now - self._last_request_at
            if gap < self._config.min_interval_sec:
                self._sleeper(self._config.min_interval_sec - gap)
                now = self._clock()

        window_start = now - 60.0
        while self._request_times and self._request_times[0] <= window_start:
            self._request_times.popleft()

        if len(self._request_times) >= self._config.max_requests_per_min:
            wait = (self._request_times[0] + 60.0) - now
            if wait > 0:
                self._sleeper(wait)
                now = self._clock()
            while self._request_times and self._request_times[0] <= (now - 60.0):
                self._request_times.popleft()

        self._request_times.append(now)
        self._last_request_at = now

    def _request_with_retry(
        self, method: str, path: str, params: dict[str, str]
    ) -> tuple[httpx.Response | None, str | None]:
        attempts = max(1, self._config.max_retries + 1)
        last_err: str | None = None

        for attempt in range(attempts):
            try:
                with self._lock:
                    self._throttle_locked()
                resp = self._client.request(method, path, params=params)
                if resp.status_code == 200:
                    return resp, None
                if resp.status_code in (401, 403, 404):
                    return None, f"HTTP {resp.status_code} from NTES"
                last_err = f"HTTP {resp.status_code} from NTES"
            except httpx.TimeoutException:
                last_err = "NTES request timed out"
            except httpx.HTTPError as exc:
                last_err = f"HTTP error: {exc}"
            except Exception as exc:
                last_err = f"Unexpected transport error: {exc}"

            if attempt < attempts - 1:
                delay = self._config.backoff_base_sec * (2**attempt) + (self._rng() * 0.25)
                self._sleeper(delay)

        return None, last_err

    def _parse_train_response(
        self,
        resp: httpx.Response,
        train_no: str,
        station_code: str,
        service_date: str,
        fetched_at: str,
        fetch_ts: float,
    ) -> DelayReading:
        body = resp.text.strip()
        if not body:
            return self._error_reading(
                train_no, station_code, service_date, fetched_at, "MISSING", "Empty NTES response"
            )

        content_type = resp.headers.get("content-type", "").lower()
        if "json" in content_type or body.startswith("{") or body.startswith("["):
            return self._parse_train_json(
                body, train_no, station_code, service_date, fetched_at, fetch_ts
            )
        return self._parse_train_html(
            body, train_no, station_code, service_date, fetched_at, fetch_ts
        )

    def _parse_train_json(
        self,
        body: str,
        train_no: str,
        station_code: str,
        service_date: str,
        fetched_at: str,
        fetch_ts: float,
    ) -> DelayReading:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            return self._error_reading(
                train_no,
                station_code,
                service_date,
                fetched_at,
                "ERROR",
                f"Garbled JSON from NTES: {exc}",
            )

        if not isinstance(payload, dict):
            return self._error_reading(
                train_no, station_code, service_date, fetched_at, "ERROR", "Unexpected JSON shape"
            )

        record = payload.get("station_status") or payload
        if isinstance(payload.get("stations"), list):
            match = next(
                (
                    s
                    for s in payload["stations"]
                    if str(s.get("station_code", "")).upper() == station_code
                ),
                None,
            )
            if match is None:
                return self._error_reading(
                    train_no,
                    station_code,
                    service_date,
                    fetched_at,
                    "MISSING",
                    f"Station {station_code} not present in NTES payload",
                )
            record = match

        return self._build_reading_from_record(
            record, train_no, station_code, service_date, fetched_at, fetch_ts
        )

    def _parse_train_html(
        self,
        body: str,
        train_no: str,
        station_code: str,
        service_date: str,
        fetched_at: str,
        fetch_ts: float,
    ) -> DelayReading:
        parser = _StationTableParser()
        try:
            parser.feed(body)
        except Exception as exc:
            return self._error_reading(
                train_no,
                station_code,
                service_date,
                fetched_at,
                "ERROR",
                f"HTML parse failure: {exc}",
            )

        if not parser.rows:
            return self._error_reading(
                train_no,
                station_code,
                service_date,
                fetched_at,
                "ERROR",
                "Garbled or unrecognized HTML response from NTES",
            )

        observed_at = self._extract_observed_at_from_html(body)
        for row in parser.rows:
            if len(row) >= 5 and row[0].strip().upper() == station_code:
                sched_arr = _combine_hhmm(service_date, row[1])
                exp_arr = _combine_hhmm(service_date, row[2])
                sched_dep = _combine_hhmm(service_date, row[3])
                exp_dep = _combine_hhmm(service_date, row[4])
                delay_min = _parse_delay_int(row[5]) if len(row) > 5 else None
                platform = row[6].strip() if len(row) > 6 and row[6].strip() not in ("", "-") else None
                status = self._classify_status(delay_min, observed_at, fetch_ts, explicit_stale=False)
                detail = (
                    "Upstream observation is stale"
                    if status == "STALE"
                    else ("No delay reported by NTES" if status == "MISSING" else None)
                )
                return DelayReading(
                    train_no=train_no,
                    station_code=station_code,
                    service_date=service_date,
                    sched_arr=sched_arr,
                    sched_dep=sched_dep,
                    exp_arr=exp_arr,
                    exp_dep=exp_dep,
                    delay_min=delay_min,
                    platform=platform,
                    status=status,
                    observed_at=observed_at,
                    fetched_at=fetched_at,
                    source="ntes_live",
                    detail=detail,
                )

        return self._error_reading(
            train_no,
            station_code,
            service_date,
            fetched_at,
            "MISSING",
            f"Station {station_code} not found in NTES HTML table",
        )

    def _parse_board_response(
        self,
        resp: httpx.Response,
        station_code: str,
        fetched_at: str,
        fetch_ts: float,
    ) -> list[DelayReading]:
        body = resp.text.strip()
        if not body:
            return []

        default_date = datetime.fromtimestamp(fetch_ts, tz=IST).date().isoformat()
        content_type = resp.headers.get("content-type", "").lower()

        if "json" in content_type or body.startswith("{") or body.startswith("["):
            try:
                payload = json.loads(body)
            except json.JSONDecodeError as exc:
                LOGGER.warning("Garbled station board JSON for %s: %s", station_code, exc)
                return []

            rows = payload.get("trains", []) if isinstance(payload, dict) else payload
            if not isinstance(rows, list):
                return []
            board_obs = payload.get("observed_at") if isinstance(payload, dict) else None
            readings: list[DelayReading] = []
            for item in rows:
                if not isinstance(item, dict):
                    continue
                t_no = str(item.get("train_no", "")).strip()
                if not t_no:
                    continue
                s_date = str(item.get("service_date") or default_date)
                merged = dict(item)
                if board_obs and not merged.get("observed_at"):
                    merged["observed_at"] = board_obs
                readings.append(
                    self._build_reading_from_record(
                        merged, t_no, station_code, s_date, fetched_at, fetch_ts
                    )
                )
            return readings

        parser = _StationTableParser()
        try:
            parser.feed(body)
        except Exception as exc:
            LOGGER.warning("Garbled station board HTML for %s: %s", station_code, exc)
            return []

        observed_at = self._extract_observed_at_from_html(body)
        readings = []
        for row in parser.rows:
            if len(row) >= 5 and re.match(r"^\d{5}$", row[0].strip()):
                t_no = row[0].strip()
                delay_min = _parse_delay_int(row[5]) if len(row) > 5 else None
                platform = row[6].strip() if len(row) > 6 and row[6].strip() not in ("", "-") else None
                status = self._classify_status(delay_min, observed_at, fetch_ts, explicit_stale=False)
                readings.append(
                    DelayReading(
                        train_no=t_no,
                        station_code=station_code,
                        service_date=default_date,
                        sched_arr=_combine_hhmm(default_date, row[1]),
                        sched_dep=_combine_hhmm(default_date, row[3]),
                        exp_arr=_combine_hhmm(default_date, row[2]),
                        exp_dep=_combine_hhmm(default_date, row[4]),
                        delay_min=delay_min,
                        platform=platform,
                        status=status,
                        observed_at=observed_at,
                        fetched_at=fetched_at,
                        source="ntes_live",
                        detail="No delay reported by NTES" if status == "MISSING" else None,
                    )
                )
        return readings

    def _build_reading_from_record(
        self,
        record: dict[str, Any],
        train_no: str,
        station_code: str,
        service_date: str,
        fetched_at: str,
        fetch_ts: float,
    ) -> DelayReading:
        if record.get("missing") is True:
            return self._error_reading(
                train_no,
                station_code,
                service_date,
                fetched_at,
                "MISSING",
                str(record.get("detail") or "No live status available"),
            )

        observed_at = _parse_iso_ts(record.get("observed_at"), default_tz=UTC)
        delay_min = _parse_delay_int(record.get("delay_min"))
        explicit_stale = bool(record.get("stale", False))
        status = self._classify_status(delay_min, observed_at, fetch_ts, explicit_stale)
        detail = record.get("detail")
        if detail is None:
            if status == "STALE":
                detail = "Upstream observation exceeds stale_after_sec"
            elif status == "MISSING":
                detail = "No delay reported by NTES"

        platform = record.get("platform")
        return DelayReading(
            train_no=train_no,
            station_code=station_code,
            service_date=service_date,
            sched_arr=_combine_hhmm(service_date, record.get("sched_arr")),
            sched_dep=_combine_hhmm(service_date, record.get("sched_dep")),
            exp_arr=_combine_hhmm(service_date, record.get("exp_arr")),
            exp_dep=_combine_hhmm(service_date, record.get("exp_dep")),
            delay_min=delay_min,
            platform=str(platform) if platform is not None else None,
            status=status,  # type: ignore[arg-type]
            observed_at=observed_at,
            fetched_at=fetched_at,
            source="ntes_live",
            detail=str(detail) if detail is not None else None,
        )

    def _classify_status(
        self,
        delay_min: int | None,
        observed_at: str | None,
        fetch_ts: float,
        explicit_stale: bool,
    ) -> str:
        if delay_min is None:
            return "MISSING"
        if explicit_stale:
            return "STALE"
        if observed_at is not None:
            obs_dt = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
            if (fetch_ts - obs_dt.timestamp()) > self._config.stale_after_sec:
                return "STALE"
        return "OK"

    @staticmethod
    def _extract_observed_at_from_html(body: str) -> str | None:
        m = re.search(r"data-observed-at=[\"']([^\"']+)[\"']", body)
        if m:
            return _parse_iso_ts(m.group(1), default_tz=UTC)
        return None

    @staticmethod
    def _error_reading(
        train_no: str,
        station_code: str,
        service_date: str,
        fetched_at: str,
        status: str,
        detail: str,
    ) -> DelayReading:
        return DelayReading(
            train_no=train_no,
            station_code=station_code,
            service_date=service_date,
            sched_arr=None,
            sched_dep=None,
            exp_arr=None,
            exp_dep=None,
            delay_min=None,
            platform=None,
            status=status,  # type: ignore[arg-type]
            observed_at=None,
            fetched_at=fetched_at,
            source="ntes_live",
            detail=detail,
        )
