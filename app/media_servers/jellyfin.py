from __future__ import annotations

from typing import Any

import aiohttp

from app.services.settings import SettingsService


class JellyfinError(Exception):
    pass


class JellyfinClient:
    def __init__(self, http: aiohttp.ClientSession, settings: SettingsService) -> None:
        self.http = http
        self.settings = settings

    @property
    def base_url(self) -> str:
        return self.settings.get("jellyfin_url").rstrip("/")

    def _headers(self) -> dict[str, str]:
        token = self.settings.get("jellyfin_api_key")
        headers = {
            "Accept": "application/json",
            "Authorization": (
                'MediaBrowser Client="AnimeVault", Device="AnimeVault", '
                f'DeviceId="animevault", Version="0.2.0", Token="{token}"'
            ),
        }
        if token:
            headers["X-Emby-Token"] = token
        return headers

    async def test_connection(self) -> dict[str, Any]:
        url = f"{self.base_url}/System/Info"
        try:
            async with self.http.get(
                url,
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status >= 400:
                    public = f"{self.base_url}/System/Info/Public"
                    async with self.http.get(public, timeout=aiohttp.ClientTimeout(total=10)) as pub:
                        if pub.status >= 400:
                            raise JellyfinError(f"Jellyfin HTTP {resp.status}")
                        data = await pub.json(content_type=None)
                        return {
                            "ok": True,
                            "authenticated": False,
                            "server": data.get("ServerName"),
                            "version": data.get("Version"),
                        }
                data = await resp.json(content_type=None)
                return {
                    "ok": True,
                    "authenticated": True,
                    "server": data.get("ServerName"),
                    "version": data.get("Version"),
                }
        except aiohttp.ClientError as exc:
            raise JellyfinError(f"No se pudo conectar a Jellyfin: {exc}") from exc

    async def refresh(self, library_path: str | None = None) -> None:
        headers = self._headers()
        timeout = aiohttp.ClientTimeout(total=30)
        try:
            if library_path:
                payload = {"Updates": [{"Path": library_path, "UpdateType": "Created"}]}
                async with self.http.post(
                    f"{self.base_url}/Library/Media/Updated",
                    json=payload,
                    headers=headers,
                    timeout=timeout,
                ) as resp:
                    if resp.status < 400:
                        return
            async with self.http.post(
                f"{self.base_url}/Library/Refresh",
                headers=headers,
                timeout=timeout,
            ) as resp:
                if resp.status >= 400:
                    raise JellyfinError(f"Refresh Jellyfin HTTP {resp.status}")
        except aiohttp.ClientError as exc:
            raise JellyfinError(f"Refresh Jellyfin falló: {exc}") from exc
