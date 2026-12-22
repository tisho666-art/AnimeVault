from __future__ import annotations

from typing import Any

import aiohttp
from sqlalchemy.orm import Session

from app.db.models import DownloadJob, Indexer, LibraryItem
from app.downloaders.qbittorrent import QBittorrentClient, QBittorrentError
from app.media_servers.jellyfin import JellyfinClient, JellyfinError
from app.media_servers.plex import PlexClient, PlexError
from app.services.settings import SettingsService


async def test_flaresolverr(http: aiohttp.ClientSession, settings: SettingsService) -> dict[str, Any]:
    url = settings.get("flaresolverr_url").rstrip("/")
    if not url:
        return {"ok": False, "error": "FLARESOLVERR_URL vacío"}
    try:
        async with http.post(
            url,
            json={"cmd": "sessions.list"},
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            data = await resp.json(content_type=None)
            ok = resp.status < 400 and str(data.get("status", "")).lower() in {"ok", ""}
            return {"ok": ok or resp.status < 400, "status": data.get("status"), "version": data.get("version")}
    except aiohttp.ClientError as exc:
        return {"ok": False, "error": str(exc)}


async def collect_status(session: Session, http: aiohttp.ClientSession, settings: SettingsService) -> dict[str, Any]:
    qbit: dict[str, Any]
    try:
        qbit = await QBittorrentClient(http, settings).test_connection()
    except QBittorrentError as exc:
        qbit = {"ok": False, "error": str(exc)}
    try:
        jellyfin = await JellyfinClient(http, settings).test_connection()
    except JellyfinError as exc:
        jellyfin = {"ok": False, "error": str(exc)}
    try:
        plex = await PlexClient(http, settings).test_connection()
    except PlexError as exc:
        plex = {"ok": False, "error": str(exc)}
    flaresolverr = await test_flaresolverr(http, settings)
    return {
        "app": settings.get("app_name"),
        "qbit": qbit,
        "jellyfin": jellyfin,
        "plex": plex,
        "flaresolverr": flaresolverr,
        "indexers": session.query(Indexer).filter(Indexer.enabled == 1).count(),
        "watchlist": session.query(LibraryItem).count(),
        "downloads": session.query(DownloadJob).count(),
        "telegram_enabled": settings.get_bool("telegram_enabled"),
        "telegram_polling_enabled": settings.get_bool("telegram_polling_enabled"),
    }
