"""MAL por Jikan v4, o API v2 si hay Client ID."""

from __future__ import annotations

from typing import Any

import aiohttp

from app.services.settings import SettingsService

JIKAN_URL = "https://api.jikan.moe/v4"
MAL_V2_URL = "https://api.myanimelist.net/v2"
MAL_FIELDS = (
    "id,title,main_picture,alternative_titles,synopsis,media_type,status,"
    "num_episodes,start_season,start_date"
)


class MalError(Exception):
    pass


def _year_from_date(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(str(value)[:4])
    except ValueError:
        return None


def normalize_jikan(item: dict[str, Any]) -> dict[str, Any]:
    images = ((item.get("images") or {}).get("jpg")) or {}
    titles = item.get("titles") or []
    aliases = []
    title_english = item.get("title_english")
    title_native = item.get("title_japanese")
    for entry in titles:
        if entry.get("title"):
            aliases.append(
                {
                    "alias": entry["title"],
                    "language": (entry.get("type") or "").lower() or None,
                    "source": "mal",
                }
            )
    official = title_english or item.get("title") or title_native or "Unknown"
    aired = (item.get("aired") or {}).get("prop") or {}
    year = ((aired.get("from") or {}).get("year")) or item.get("year")
    return {
        "anilist_id": None,
        "mal_id": item.get("mal_id"),
        "title_official": official,
        "title_romaji": item.get("title"),
        "title_english": title_english,
        "title_native": title_native,
        "format": (item.get("type") or "").upper() or None,
        "status": item.get("status"),
        "season": item.get("season"),
        "season_year": year,
        "episode_count": item.get("episodes"),
        "synopsis": item.get("synopsis"),
        "cover_url": images.get("large_image_url") or images.get("image_url"),
        "banner_url": None,
        "metadata_source": "mal",
        "aliases": aliases,
    }


def normalize_mal_v2(node: dict[str, Any]) -> dict[str, Any]:
    alt = node.get("alternative_titles") or {}
    picture = node.get("main_picture") or {}
    season = node.get("start_season") or {}
    aliases = []
    if alt.get("ja"):
        aliases.append({"alias": alt["ja"], "language": "ja", "source": "mal"})
    if alt.get("en"):
        aliases.append({"alias": alt["en"], "language": "en", "source": "mal"})
    for synonym in alt.get("synonyms") or []:
        aliases.append({"alias": synonym, "language": None, "source": "mal"})
    official = alt.get("en") or node.get("title") or "Unknown"
    return {
        "anilist_id": None,
        "mal_id": node.get("id"),
        "title_official": official,
        "title_romaji": node.get("title"),
        "title_english": alt.get("en"),
        "title_native": alt.get("ja"),
        "format": (node.get("media_type") or "").upper() or None,
        "status": node.get("status"),
        "season": season.get("season"),
        "season_year": season.get("year") or _year_from_date(node.get("start_date")),
        "episode_count": node.get("num_episodes"),
        "synopsis": node.get("synopsis"),
        "cover_url": picture.get("large") or picture.get("medium"),
        "banner_url": None,
        "metadata_source": "mal",
        "aliases": aliases,
    }


class MalClient:
    def __init__(self, http: aiohttp.ClientSession, settings: SettingsService) -> None:
        self.http = http
        self.settings = settings

    def use_mal_v2(self) -> bool:
        return bool(self.settings.get("mal_client_id").strip())

    async def _get(self, url: str, headers: dict[str, str] | None = None, params: dict | None = None) -> Any:
        try:
            async with self.http.get(
                url,
                headers=headers,
                params=params,
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                data = await resp.json(content_type=None)
                if resp.status >= 400:
                    raise MalError(f"MAL HTTP {resp.status}")
                return data
        except aiohttp.ClientError as exc:
            raise MalError(f"MAL no disponible: {exc}") from exc

    async def search(self, title: str, limit: int = 10) -> list[dict[str, Any]]:
        if self.settings.get("mal_client_id").strip():
            data = await self._get(
                f"{MAL_V2_URL}/anime",
                headers={"X-MAL-CLIENT-ID": self.settings.get("mal_client_id").strip()},
                params={"q": title, "limit": min(limit, 100), "fields": MAL_FIELDS},
            )
            return [normalize_mal_v2(entry.get("node") or {}) for entry in data.get("data") or []]
        data = await self._get(
            f"{JIKAN_URL}/anime",
            params={"q": title, "limit": min(limit, 25), "sfw": "true"},
        )
        return [normalize_jikan(item) for item in data.get("data") or []]

    async def get(self, mal_id: int) -> dict[str, Any]:
        if self.settings.get("mal_client_id").strip():
            data = await self._get(
                f"{MAL_V2_URL}/anime/{mal_id}",
                headers={"X-MAL-CLIENT-ID": self.settings.get("mal_client_id").strip()},
                params={"fields": MAL_FIELDS},
            )
            return normalize_mal_v2(data)
        data = await self._get(f"{JIKAN_URL}/anime/{mal_id}")
        return normalize_jikan(data.get("data") or {})

    async def user_list(self, username: str, status: str) -> list[dict[str, Any]]:
        # watching / plantowatch
        jikan_status = "watching" if status in {"currently_watching", "watching", "CURRENT"} else "plantowatch"
        data = await self._get(
            f"{JIKAN_URL}/users/{username}/animelist",
            params={"status": jikan_status},
        )
        results = []
        for entry in data.get("data") or []:
            anime = entry.get("anime") or entry
            item = {
                "anilist_id": None,
                "mal_id": anime.get("mal_id"),
                "title_official": anime.get("title") or "Unknown",
                "title_romaji": anime.get("title"),
                "title_english": None,
                "title_native": None,
                "format": None,
                "status": None,
                "season": None,
                "season_year": None,
                "episode_count": None,
                "synopsis": None,
                "cover_url": ((anime.get("images") or {}).get("jpg") or {}).get("image_url"),
                "banner_url": None,
                "metadata_source": "mal",
                "aliases": [],
                "remote_list_status": jikan_status,
            }
            results.append(item)
        return results
