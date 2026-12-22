from __future__ import annotations

from typing import Any

import aiohttp

ANILIST_URL = "https://graphql.anilist.co"

MEDIA_FIELDS = """
id
idMal
title { romaji english native }
format
status
episodes
season
seasonYear
description(asHtml: false)
coverImage { extraLarge large }
bannerImage
synonyms
"""

SEARCH_QUERY = f"""
query ($search: String, $page: Int, $perPage: Int) {{
  Page(page: $page, perPage: $perPage) {{
    media(search: $search, type: ANIME, sort: SEARCH_MATCH) {{
      {MEDIA_FIELDS}
    }}
  }}
}}
"""

BY_ID_QUERY = f"""
query ($id: Int) {{
  Media(id: $id, type: ANIME) {{
    {MEDIA_FIELDS}
  }}
}}
"""

LIST_QUERY = """
query ($name: String, $status: MediaListStatus) {
  MediaListCollection(userName: $name, type: ANIME, status: $status) {
    lists {
      entries {
        status
        media {
          id
          idMal
          title { romaji english native }
          format
          status
          episodes
          seasonYear
          coverImage { large }
        }
      }
    }
  }
}
"""


class AniListError(Exception):
    pass


def normalize_anilist(media: dict[str, Any]) -> dict[str, Any]:
    title = media.get("title") or {}
    cover = media.get("coverImage") or {}
    official = title.get("english") or title.get("romaji") or title.get("native") or "Unknown"
    aliases = []
    for lang, key in (("romaji", "romaji"), ("en", "english"), ("ja", "native")):
        value = title.get(key)
        if value:
            aliases.append({"alias": value, "language": lang, "source": "anilist"})
    for synonym in media.get("synonyms") or []:
        if synonym:
            aliases.append({"alias": synonym, "language": None, "source": "anilist"})
    return {
        "anilist_id": media.get("id"),
        "mal_id": media.get("idMal"),
        "title_official": official,
        "title_romaji": title.get("romaji"),
        "title_english": title.get("english"),
        "title_native": title.get("native"),
        "format": media.get("format"),
        "status": media.get("status"),
        "season": media.get("season"),
        "season_year": media.get("seasonYear"),
        "episode_count": media.get("episodes"),
        "synopsis": media.get("description"),
        "cover_url": cover.get("extraLarge") or cover.get("large"),
        "banner_url": media.get("bannerImage"),
        "metadata_source": "anilist",
        "aliases": aliases,
    }


class AniListClient:
    def __init__(self, http: aiohttp.ClientSession) -> None:
        self.http = http

    async def _post(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        try:
            async with self.http.post(
                ANILIST_URL,
                json={"query": query, "variables": variables},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                data = await resp.json(content_type=None)
                if resp.status >= 400:
                    raise AniListError(f"AniList HTTP {resp.status}")
        except aiohttp.ClientError as exc:
            raise AniListError(f"AniList no disponible: {exc}") from exc
        if data.get("errors"):
            raise AniListError(data["errors"][0].get("message") or "Error GraphQL")
        return data.get("data") or {}

    async def search(self, title: str, limit: int = 10) -> list[dict[str, Any]]:
        data = await self._post(SEARCH_QUERY, {"search": title, "page": 1, "perPage": limit})
        media = ((data.get("Page") or {}).get("media")) or []
        return [normalize_anilist(item) for item in media if item]

    async def get(self, anilist_id: int) -> dict[str, Any]:
        data = await self._post(BY_ID_QUERY, {"id": anilist_id})
        media = data.get("Media")
        if not media:
            raise AniListError("Anime no encontrado en AniList")
        return normalize_anilist(media)

    async def user_list(self, username: str, status: str) -> list[dict[str, Any]]:
        # CURRENT / PLANNING
        data = await self._post(LIST_QUERY, {"name": username, "status": status})
        collection = data.get("MediaListCollection") or {}
        entries: list[dict[str, Any]] = []
        for group in collection.get("lists") or []:
            for entry in group.get("entries") or []:
                media = entry.get("media") or {}
                item = normalize_anilist(media)
                item["remote_list_status"] = entry.get("status") or status
                entries.append(item)
        return entries
