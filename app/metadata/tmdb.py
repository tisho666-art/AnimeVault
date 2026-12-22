"""TMDB por la API oficial. La clave se lee de ajustes o entorno y queda vacía por defecto."""

from __future__ import annotations

from typing import Any

import aiohttp

from app.services.settings import SettingsService

TMDB_URL = "https://api.themoviedb.org/3"
TMDB_IMAGE = "https://image.tmdb.org/t/p/w500"


class TmdbError(Exception):
    pass


def tmdb_api_key(settings: SettingsService) -> str:
    stored = (settings.get("tmdb_api_key") or "").strip()
    if stored:
        return stored
    return (settings.env.tmdb_api_key or "").strip()


def _year(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(str(value)[:4])
    except ValueError:
        return None


def normalize_tmdb(item: dict[str, Any], media_type: str) -> dict[str, Any]:
    title = item.get("name") or item.get("title") or item.get("original_name") or item.get("original_title") or "Unknown"
    original = item.get("original_name") or item.get("original_title")
    poster = item.get("poster_path")
    backdrop = item.get("backdrop_path")
    date = item.get("first_air_date") or item.get("release_date")
    aliases = []
    for alias in (title, original):
        if alias:
            aliases.append({"alias": alias, "language": None, "source": "tmdb"})
    return {
        "tmdb_id": item.get("id"),
        "title_official": title,
        "title_romaji": original,
        "title_english": title,
        "title_native": original,
        "format": "MOVIE" if media_type == "movie" else "TV",
        "status": None,
        "season_year": _year(date),
        "episode_count": item.get("number_of_episodes"),
        "synopsis": item.get("overview"),
        "cover_url": f"{TMDB_IMAGE}{poster}" if poster else None,
        "banner_url": f"https://image.tmdb.org/t/p/w780{backdrop}" if backdrop else None,
        "metadata_source": "tmdb",
        "aliases": aliases,
    }


class TmdbClient:
    def __init__(self, http: aiohttp.ClientSession, settings: SettingsService) -> None:
        self.http = http
        self.settings = settings

    def configured(self) -> bool:
        return bool(tmdb_api_key(self.settings))

    async def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        key = tmdb_api_key(self.settings)
        if not key:
            raise TmdbError("TMDB necesita una API key. Añádela en Configuración o en TMDB_API_KEY.")
        query = dict(params)
        query["api_key"] = key
        try:
            async with self.http.get(
                f"{TMDB_URL}{path}",
                params=query,
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status in {401, 403}:
                    raise TmdbError("TMDB rechazó la API key.")
                if resp.status >= 400:
                    raise TmdbError(f"TMDB HTTP {resp.status}")
                return await resp.json(content_type=None)
        except aiohttp.ClientError as exc:
            raise TmdbError("TMDB no disponible.") from exc

    async def search(self, title: str, limit: int = 10) -> list[dict[str, Any]]:
        data = await self._get("/search/tv", {"query": title, "language": "es-MX", "include_adult": "false"})
        results = [normalize_tmdb(item, "tv") for item in (data.get("results") or []) if item]
        if len(results) < limit:
            movies = await self._get("/search/movie", {"query": title, "language": "es-MX", "include_adult": "false"})
            results.extend(normalize_tmdb(item, "movie") for item in (movies.get("results") or []) if item)
        return results[:limit]
