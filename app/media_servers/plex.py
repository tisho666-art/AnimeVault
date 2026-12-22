from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import aiohttp

from app.services.settings import SettingsService


class PlexError(Exception):
    pass


class PlexClient:
    def __init__(self, http: aiohttp.ClientSession, settings: SettingsService) -> None:
        self.http = http
        self.settings = settings

    @property
    def base_url(self) -> str:
        return self.settings.get("plex_url").rstrip("/")

    def _headers(self) -> dict[str, str]:
        token = self.settings.get("plex_token")
        headers = {"Accept": "application/json"}
        if token:
            headers["X-Plex-Token"] = token
        return headers

    async def test_connection(self) -> dict[str, Any]:
        url = f"{self.base_url}/identity"
        try:
            async with self.http.get(
                url,
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status >= 400:
                    raise PlexError(f"Plex HTTP {resp.status}")
                text = await resp.text()
                return {"ok": True, "body": text[:500]}
        except aiohttp.ClientError as exc:
            raise PlexError(f"No se pudo conectar a Plex: {exc}") from exc

    async def refresh(self, library_path: str | None = None) -> None:
        section = self.settings.get("plex_library_section_id").strip()
        token = self.settings.get("plex_token")
        if not section:
            raise PlexError("PLEX_LIBRARY_SECTION_ID vacío")
        params = {}
        if token:
            params["X-Plex-Token"] = token
        if library_path:
            params["path"] = library_path
        query = f"?{urlencode(params)}" if params else ""
        url = f"{self.base_url}/library/sections/{section}/refresh{query}"
        try:
            async with self.http.get(
                url,
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                if resp.status >= 400:
                    raise PlexError(f"Refresh Plex HTTP {resp.status}")
        except aiohttp.ClientError as exc:
            raise PlexError(f"Refresh Plex falló: {exc}") from exc
