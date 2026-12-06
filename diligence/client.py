"""CoinGecko HTTP client with disk caching, retry handling, and source traceability."""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable


PLAN_CONFIG = {
    "pro": {
        "base_url": "https://pro-api.coingecko.com/api/v3",
        "header": "x-cg-pro-api-key",
    },
    "demo": {
        "base_url": "https://api.coingecko.com/api/v3",
        "header": "x-cg-demo-api-key",
    },
}


class ConfigurationError(Exception):
    """Raised when environment configuration is invalid."""


class MissingApiKeyError(ConfigurationError):
    """Raised when COINGECKO_API_KEY is required for live commands but missing."""


class ApiAuthError(Exception):
    """Raised when CoinGecko rejects authentication (HTTP 401 or 403)."""


@dataclass
class SourceEntry:
    """Single traced data fetch recorded for the Source Appendix."""

    key: str
    source: str
    endpoint: str
    status: int | str
    fetched_at: str
    cached: bool = False
    note: str = ""


class SourceLog:
    """Ordered registry of API and RPC requests mapped to [S1], [S2], ... keys."""

    def __init__(self) -> None:
        self._entries: list[SourceEntry] = []
        self._by_key: dict[str, SourceEntry] = {}

    def record(
        self,
        source: str,
        endpoint: str,
        status: int | str,
        fetched_at: str | None = None,
        cached: bool = False,
        note: str = "",
    ) -> SourceEntry:
        """Append a source call and return its assigned SourceEntry."""
        ts = fetched_at or utc_now_iso()
        key = f"S{len(self._entries) + 1}"
        entry = SourceEntry(
            key=key,
            source=source,
            endpoint=endpoint,
            status=status,
            fetched_at=ts,
            cached=cached,
            note=note,
        )
        self._entries.append(entry)
        self._by_key[key] = entry
        return entry

    @property
    def entries(self) -> list[SourceEntry]:
        """Return all recorded source entries in call order."""
        return list(self._entries)

    def get(self, key: str) -> SourceEntry | None:
        """Look up a SourceEntry by its S# key."""
        return self._by_key.get(key)

    def merge_from(self, other: SourceLog) -> dict[str, str]:
        """Import entries from another SourceLog and return old_key -> new_key mapping."""
        mapping: dict[str, str] = {}
        for entry in other.entries:
            new_entry = self.record(
                source=entry.source,
                endpoint=entry.endpoint,
                status=entry.status,
                fetched_at=entry.fetched_at,
                cached=entry.cached,
                note=entry.note,
            )
            mapping[entry.key] = new_entry.key
        return mapping


@dataclass
class ApiResult:
    """Structured result from a CoinGecko API call."""

    ok: bool
    status: int | str
    data: Any
    source_entry: SourceEntry
    error: str | None = None
    cached: bool = False


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as ISO-8601 with Z suffix."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _format_endpoint(path: str, params: dict[str, Any] | None) -> str:
    """Format endpoint path + sorted/clean query string for logs and URLs."""
    clean_path = "/" + path.lstrip("/")
    if not params:
        return clean_path
    filtered = [(k, v) for k, v in params.items() if v is not None]
    if not filtered:
        return clean_path
    return f"{clean_path}?{urllib.parse.urlencode(filtered)}"


def _parse_retry_after(headers: Any) -> float | None:
    """Parse HTTP Retry-After header (seconds or HTTP-date), capped to [0.0, 10.0]."""
    if not headers:
        return None
    raw = headers.get("Retry-After") if hasattr(headers, "get") else None
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        secs = float(cleaned)
    except ValueError:
        try:
            target_dt = parsedate_to_datetime(cleaned)
        except (TypeError, ValueError, IndexError):
            return None
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=timezone.utc)
        secs = (target_dt.astimezone(timezone.utc) - datetime.now(timezone.utc)).total_seconds()
    if secs < 0:
        return 0.0
    return min(10.0, secs)


class CoinGeckoClient:
    """Stdlib CoinGecko REST client with 120s disk cache, retry handling, and SourceLog."""

    def __init__(
        self,
        api_key: str,
        plan: str = "pro",
        cache_dir: str | Path = ".cache",
        cache_ttl: int = 120,
        use_cache: bool = True,
        timeout: float = 15.0,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        normalized_plan = (plan or "pro").strip().lower()
        if normalized_plan not in PLAN_CONFIG:
            raise ConfigurationError(
                f"Invalid COINGECKO_PLAN={plan!r}; expected 'pro' or 'demo'."
            )
        cleaned_key = (api_key or "").strip()
        if not cleaned_key:
            raise MissingApiKeyError(
                "COINGECKO_API_KEY is not set. Export COINGECKO_API_KEY or run "
                "`python3 -m diligence demo` for the offline fixture demo."
            )
        self.api_key = cleaned_key
        self.plan = normalized_plan
        self.base_url = PLAN_CONFIG[normalized_plan]["base_url"]
        self.auth_header = PLAN_CONFIG[normalized_plan]["header"]
        self.cache_dir = Path(cache_dir)
        self.cache_ttl = cache_ttl
        self.use_cache = use_cache
        self.timeout = timeout
        self._sleep = sleeper
        self._last_retry_after: float | None = None

    @classmethod
    def from_env(
        cls,
        cache_dir: str | Path = ".cache",
        cache_ttl: int = 120,
        use_cache: bool = True,
        timeout: float = 15.0,
    ) -> CoinGeckoClient:
        """Instantiate CoinGeckoClient from COINGECKO_API_KEY and COINGECKO_PLAN."""
        api_key = os.environ.get("COINGECKO_API_KEY", "").strip()
        plan = os.environ.get("COINGECKO_PLAN", "pro").strip() or "pro"
        return cls(
            api_key=api_key,
            plan=plan,
            cache_dir=cache_dir,
            cache_ttl=cache_ttl,
            use_cache=use_cache,
            timeout=timeout,
        )

    def _cache_path(self, full_url: str) -> Path:
        digest = hashlib.sha256(f"{self.plan}:{full_url}".encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def _read_cache(self, full_url: str) -> dict[str, Any] | None:
        if not self.use_cache:
            return None
        path = self._cache_path(full_url)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            cached_epoch = float(payload.get("cached_epoch", 0))
            if time.time() - cached_epoch > self.cache_ttl:
                return None
            return payload
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None

    def _write_cache(
        self, full_url: str, endpoint: str, status: int, fetched_at: str, data: Any
    ) -> None:
        if not self.use_cache:
            return
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path = self._cache_path(full_url)
            payload = {
                "endpoint": endpoint,
                "status": status,
                "fetched_at": fetched_at,
                "cached_epoch": time.time(),
                "data": data,
            }
            path.write_text(json.dumps(payload), encoding="utf-8")
        except OSError:
            pass

    def _http_get_once(self, full_url: str) -> tuple[int | str, Any, str | None]:
        self._last_retry_after = None
        req = urllib.request.Request(
            full_url,
            method="GET",
            headers={
                "Accept": "application/json",
                "User-Agent": "solana-token-diligence/0.1",
                self.auth_header: self.api_key,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = getattr(resp, "status", 200)
                try:
                    return status, json.loads(raw), None
                except json.JSONDecodeError as exc:
                    return status, None, f"Invalid JSON response: {exc}"
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                self._last_retry_after = _parse_retry_after(getattr(exc, "headers", None))
            body_preview = ""
            try:
                raw_err = exc.read().decode("utf-8", errors="replace")
                parsed_err = json.loads(raw_err)
                if isinstance(parsed_err, dict):
                    err_obj = parsed_err.get("status")
                    status_msg = err_obj.get("error_message") if isinstance(err_obj, dict) else None
                    body_preview = str(parsed_err.get("error") or status_msg or "")
            except Exception:
                body_preview = ""
            msg = f"HTTP {exc.code}: {exc.reason}"
            if body_preview:
                msg = f"{msg} ({body_preview[:160]})"
            return exc.code, None, msg
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return "error", None, f"Network error: {exc}"

    def get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        source_log: SourceLog | None = None,
        raise_on_auth: bool = False,
    ) -> ApiResult:
        """Perform a cached GET request against CoinGecko API with 429/5xx/network retry."""
        endpoint = _format_endpoint(path, params)
        full_url = f"{self.base_url}{endpoint}"
        log = source_log if source_log is not None else SourceLog()

        cached = self._read_cache(full_url)
        if cached is not None:
            entry = log.record(
                source="CoinGecko",
                endpoint=endpoint,
                status=cached.get("status", 200),
                fetched_at=cached.get("fetched_at"),
                cached=True,
                note="cache hit",
            )
            return ApiResult(
                ok=True,
                status=entry.status,
                data=cached.get("data"),
                source_entry=entry,
                cached=True,
            )

        self._last_retry_after = None
        status, data, err = self._http_get_once(full_url)
        note = ""
        retry_reason: str | None = None
        backoff = 2.0
        if status == 429:
            retry_reason = "429"
            if self._last_retry_after is not None:
                backoff = self._last_retry_after
        elif isinstance(status, int) and 500 <= status <= 599:
            retry_reason = str(status)
        elif status == "error":
            retry_reason = "network error"

        if retry_reason is not None:
            self._sleep(backoff)
            self._last_retry_after = None
            status, data, err = self._http_get_once(full_url)
            note = f"retried once after {retry_reason}"
            if status != 200 and err:
                note = f"{note}; {err}"

        fetched_at = utc_now_iso()
        ok = status == 200 and err is None
        if not ok and err and not note:
            note = err
        entry = log.record(
            source="CoinGecko",
            endpoint=endpoint,
            status=status,
            fetched_at=fetched_at,
            cached=False,
            note=note,
        )

        if status in (401, 403) and raise_on_auth:
            raise ApiAuthError(
                f"CoinGecko rejected the API key ({status}) on {endpoint}. "
                "Verify COINGECKO_API_KEY and COINGECKO_PLAN."
            )

        if ok:
            self._write_cache(full_url, endpoint, int(status), fetched_at, data)

        return ApiResult(
            ok=ok,
            status=status,
            data=data,
            source_entry=entry,
            error=err,
            cached=False,
        )
