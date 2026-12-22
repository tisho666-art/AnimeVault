"""Cliente HTTP asíncrono con FlareSolverr, reintentos, caché y logs."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, Mapping

import aiohttp
from sqlalchemy.orm import Session

from app.db.models import Indexer, IndexerRequestLog, SearchCache
from app.indexers.flaresolverr import decide_flaresolverr_route, detect_cloudflare
from app.indexers.secrets import indexer_secrets, redact_text, redact_url
from app.services.settings import SettingsService
from app.timeutil import iso_after, parse_iso, utcnow, utcnow_iso

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36 AnimeVault/0.2"
)

_MEMORY_CACHE: dict[str, tuple[float, str]] = {}


@dataclass
class HttpResponse:
    url: str
    status: int
    body: str
    headers: dict[str, str]
    used_flaresolverr: bool
    cloudflare_detected: bool
    duration_ms: int


class HttpClientError(Exception):
    def __init__(self, message: str, response: HttpResponse | None = None) -> None:
        super().__init__(message)
        self.response = response


class HttpClient:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        db: Session,
        settings: SettingsService,
    ) -> None:
        self.session = session
        self.db = db
        self.settings = settings

    def _timeouts(self, flaresolverr: bool) -> aiohttp.ClientTimeout:
        if flaresolverr:
            seconds = self.settings.get_int("flaresolverr_timeout_seconds", 60)
        else:
            seconds = self.settings.get_int("direct_timeout_seconds", 20)
        return aiohttp.ClientTimeout(total=max(seconds, 1))

    def _log(
        self,
        *,
        indexer_id: int | None,
        url: str,
        query: str | None,
        attempt: int,
        used_flaresolverr: bool,
        status: int | None,
        cloudflare: bool,
        duration_ms: int,
        success: bool,
        error: str | None,
    ) -> None:
        secrets: list[str] = []
        if indexer_id is not None:
            record = self.db.get(Indexer, indexer_id)
            if record is not None:
                secrets = indexer_secrets(record)
        self.db.add(
            IndexerRequestLog(
                indexer_id=indexer_id,
                request_url=redact_url(url),
                query=query,
                attempt=attempt,
                used_flaresolverr=1 if used_flaresolverr else 0,
                http_status=status,
                cloudflare_detected=1 if cloudflare else 0,
                duration_ms=duration_ms,
                success=1 if success else 0,
                error_message=redact_text(error, secrets) if error else None,
                created_at=utcnow_iso(),
            )
        )
        self.db.flush()

    async def _direct(
        self,
        url: str,
        headers: Mapping[str, str] | None = None,
        auth: aiohttp.BasicAuth | None = None,
    ) -> HttpResponse:
        started = time.monotonic()
        request_headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
        if headers:
            request_headers.update(headers)
        async with self.session.get(
            url,
            headers=request_headers,
            timeout=self._timeouts(False),
            allow_redirects=True,
            auth=auth,
        ) as resp:
            body = await resp.text(errors="replace")
            duration = int((time.monotonic() - started) * 1000)
            header_map = {k: v for k, v in resp.headers.items()}
            return HttpResponse(
                url=str(resp.url),
                status=resp.status,
                body=body,
                headers=header_map,
                used_flaresolverr=False,
                cloudflare_detected=detect_cloudflare(resp.status, header_map, body),
                duration_ms=duration,
            )

    async def _flaresolverr(self, url: str) -> HttpResponse:
        endpoint = self.settings.get("flaresolverr_url").rstrip("/")
        if not endpoint:
            raise HttpClientError("FLARESOLVERR_URL vacío")
        payload = {
            "cmd": "request.get",
            "url": url,
            "maxTimeout": self.settings.get_int("flaresolverr_timeout_seconds", 60) * 1000,
        }
        started = time.monotonic()
        async with self.session.post(
            endpoint,
            json=payload,
            timeout=self._timeouts(True),
        ) as resp:
            raw = await resp.text(errors="replace")
            duration = int((time.monotonic() - started) * 1000)
            if resp.status >= 400:
                raise HttpClientError(
                    f"FlareSolverr HTTP {resp.status}",
                    HttpResponse(
                        url=url,
                        status=resp.status,
                        body=raw,
                        headers={k: v for k, v in resp.headers.items()},
                        used_flaresolverr=True,
                        cloudflare_detected=False,
                        duration_ms=duration,
                    ),
                )
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise HttpClientError("FlareSolverr devolvió JSON inválido") from exc
            if str(data.get("status", "")).lower() != "ok":
                raise HttpClientError(data.get("message") or "FlareSolverr error")
            solution = data.get("solution") or {}
            body = str(solution.get("response") or "")
            status = int(solution.get("status") or 200)
            headers = solution.get("headers") or {}
            header_map = {str(k): str(v) for k, v in headers.items()} if isinstance(headers, dict) else {}
            return HttpResponse(
                url=str(solution.get("url") or url),
                status=status,
                body=body,
                headers=header_map,
                used_flaresolverr=True,
                cloudflare_detected=False,
                duration_ms=duration,
            )

    async def fetch(
        self,
        url: str,
        *,
        indexer_id: int | None = None,
        query: str | None = None,
        use_flaresolverr: bool = False,
        cloudflare_fallback: bool = True,
        retries: int = 3,
        headers: Mapping[str, str] | None = None,
        auth: aiohttp.BasicAuth | None = None,
    ) -> HttpResponse:
        last_error: Exception | None = None
        flaresolverr_url = self.settings.get("flaresolverr_url")
        force = decide_flaresolverr_route(
            use_flaresolverr=use_flaresolverr,
            cloudflare_fallback=cloudflare_fallback,
            flaresolverr_url=flaresolverr_url,
        )

        for attempt in range(1, retries + 1):
            try:
                if force.use_flaresolverr:
                    response = await self._flaresolverr(url)
                    ok = 200 <= response.status < 400
                    self._log(
                        indexer_id=indexer_id,
                        url=url,
                        query=query,
                        attempt=attempt,
                        used_flaresolverr=True,
                        status=response.status,
                        cloudflare=False,
                        duration_ms=response.duration_ms,
                        success=ok,
                        error=None if ok else f"HTTP {response.status}",
                    )
                    if ok:
                        return response
                    last_error = HttpClientError(f"HTTP {response.status}", response)
                else:
                    response = await self._direct(url, headers=headers, auth=auth)
                    decision = decide_flaresolverr_route(
                        use_flaresolverr=False,
                        cloudflare_fallback=cloudflare_fallback,
                        flaresolverr_url=flaresolverr_url,
                        direct_status=response.status,
                        headers=response.headers,
                        body=response.body,
                    )
                    if decision.use_flaresolverr:
                        self._log(
                            indexer_id=indexer_id,
                            url=url,
                            query=query,
                            attempt=attempt,
                            used_flaresolverr=False,
                            status=response.status,
                            cloudflare=True,
                            duration_ms=response.duration_ms,
                            success=False,
                            error="Cloudflare; reintento por FlareSolverr",
                        )
                        response = await self._flaresolverr(url)
                        ok = 200 <= response.status < 400
                        self._log(
                            indexer_id=indexer_id,
                            url=url,
                            query=query,
                            attempt=attempt,
                            used_flaresolverr=True,
                            status=response.status,
                            cloudflare=False,
                            duration_ms=response.duration_ms,
                            success=ok,
                            error=None if ok else f"HTTP {response.status}",
                        )
                        if ok:
                            return response
                        last_error = HttpClientError(f"HTTP {response.status}", response)
                    else:
                        ok = 200 <= response.status < 400
                        self._log(
                            indexer_id=indexer_id,
                            url=url,
                            query=query,
                            attempt=attempt,
                            used_flaresolverr=False,
                            status=response.status,
                            cloudflare=response.cloudflare_detected,
                            duration_ms=response.duration_ms,
                            success=ok,
                            error=None if ok else f"HTTP {response.status}",
                        )
                        if ok:
                            return response
                        last_error = HttpClientError(f"HTTP {response.status}", response)
            except (aiohttp.ClientError, asyncio.TimeoutError, HttpClientError) as exc:
                last_error = exc
                self._log(
                    indexer_id=indexer_id,
                    url=url,
                    query=query,
                    attempt=attempt,
                    used_flaresolverr=force.use_flaresolverr,
                    status=getattr(getattr(exc, "response", None), "status", None),
                    cloudflare=False,
                    duration_ms=0,
                    success=False,
                    error=str(exc),
                )
            if attempt < retries:
                await asyncio.sleep(min(2 ** (attempt - 1), 8))
        secrets: list[str] = []
        if indexer_id is not None:
            record = self.db.get(Indexer, indexer_id)
            if record is not None:
                secrets = indexer_secrets(record)
        message = redact_text(str(last_error) if last_error else "petición fallida", secrets)
        raise HttpClientError(message)

    def cache_get(self, cache_key: str) -> Any | None:
        now = time.time()
        cached = _MEMORY_CACHE.get(cache_key)
        if cached and cached[0] > now:
            return json.loads(cached[1])
        row = self.db.query(SearchCache).filter(SearchCache.cache_key == cache_key).one_or_none()
        if row is None:
            return None
        expires = parse_iso(row.expires_at)
        if expires is None or expires <= utcnow():
            return None
        _MEMORY_CACHE[cache_key] = (expires.timestamp(), row.result_json)
        return json.loads(row.result_json)

    def cache_set(
        self,
        cache_key: str,
        payload: Any,
        *,
        indexer_id: int | None,
        query_title: str | None,
        query_group: str | None,
        filter_resolution: str | None,
        filter_audio_subs: str | None,
        sort_by: str | None,
        ttl_seconds: int = 300,
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False)
        expires = iso_after(ttl_seconds)
        _MEMORY_CACHE[cache_key] = (time.time() + ttl_seconds, raw)
        row = self.db.query(SearchCache).filter(SearchCache.cache_key == cache_key).one_or_none()
        now = utcnow_iso()
        if row is None:
            self.db.add(
                SearchCache(
                    cache_key=cache_key,
                    indexer_id=indexer_id,
                    query_title=query_title,
                    query_group=query_group,
                    filter_resolution=filter_resolution,
                    filter_audio_subs=filter_audio_subs,
                    sort_by=sort_by,
                    result_json=raw,
                    created_at=now,
                    expires_at=expires,
                )
            )
        else:
            row.result_json = raw
            row.created_at = now
            row.expires_at = expires
            row.indexer_id = indexer_id
        self.db.flush()


def make_cache_key(parts: Mapping[str, Any]) -> str:
    blob = json.dumps(parts, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()
