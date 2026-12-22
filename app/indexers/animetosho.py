"""Indexer AnimeTosho JSON oficial."""

from __future__ import annotations

import json
from urllib.parse import urlencode

from app.indexers.base import BaseIndexer
from app.indexers.types import ReleaseResult, SearchQuery
from app.indexers.normalize import parse_datetime

DEFAULT_URL = "https://feed.animetosho.org/json"


def parse_animetosho_json(payload: str | list | dict, indexer_name: str = "AnimeTosho") -> list[ReleaseResult]:
    if isinstance(payload, str):
        data = json.loads(payload)
    else:
        data = payload
    if isinstance(data, dict):
        items = data.get("items") or data.get("data") or data.get("torrents") or []
        if isinstance(items, dict):
            items = [items]
    elif isinstance(data, list):
        items = data
    else:
        items = []
    results: list[ReleaseResult] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        guid = str(item.get("id") or item.get("nyaa_id") or item.get("info_hash") or title)
        info_hash = item.get("info_hash")
        results.append(
            ReleaseResult(
                guid=guid,
                title=title,
                indexer=indexer_name,
                info_hash=str(info_hash).lower() if info_hash else None,
                magnet_uri=item.get("magnet_uri") or item.get("magnet"),
                download_url=item.get("torrent_url") or item.get("torrent") or item.get("link"),
                size_bytes=_to_int(item.get("total_size") or item.get("size")),
                seeders=_to_int(item.get("seeders")),
                leechers=_to_int(item.get("leechers")),
                published_at=parse_datetime(item.get("timestamp") or item.get("published_at")),
            )
        )
    return results


def _to_int(value: object) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


class AnimeToshoIndexer(BaseIndexer):
    indexer_type = "animetosho"

    async def search(self, query: SearchQuery) -> list[ReleaseResult]:
        base = (self.record.base_url or DEFAULT_URL).rstrip("/")
        params = {"q": query.as_text(), "qx": "1"}
        url = f"{base}?{urlencode(params)}"
        response = await self.fetch(url, query=query.as_text())
        return self.finalize(parse_animetosho_json(response.body, self.name), query)
