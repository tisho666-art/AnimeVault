"""Indexer Nyaa.si por RSS, con respaldo HTML."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from urllib.parse import urlencode

from bs4 import BeautifulSoup

from app.indexers.base import BaseIndexer
from app.indexers.types import ReleaseResult, SearchQuery
from app.indexers.http import HttpClientError
from app.indexers.normalize import parse_datetime, parse_size

NYAA_NS = {"nyaa": "https://nyaa.si/xmlns/nyaa"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_nyaa_rss(xml_text: str, indexer_name: str = "Nyaa.si") -> list[ReleaseResult]:
    results: list[ReleaseResult] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return results
    for item in root.iter():
        if _local(item.tag) != "item":
            continue
        fields: dict[str, str] = {}
        for child in list(item):
            fields[_local(child.tag)] = (child.text or "").strip()
        title = fields.get("title") or ""
        if not title:
            continue
        guid = fields.get("guid") or fields.get("link") or title
        info_hash = fields.get("infoHash") or None
        results.append(
            ReleaseResult(
                guid=guid,
                title=title,
                indexer=indexer_name,
                info_hash=info_hash.lower() if info_hash else None,
                download_url=fields.get("link") or None,
                size_bytes=parse_size(fields.get("size")),
                seeders=_to_int(fields.get("seeders")),
                leechers=_to_int(fields.get("leechers")),
                published_at=parse_datetime(fields.get("pubDate")),
            )
        )
    return results


def parse_nyaa_html(html: str, indexer_name: str = "Nyaa.si", base_url: str = "https://nyaa.si") -> list[ReleaseResult]:
    soup = BeautifulSoup(html, "lxml")
    results: list[ReleaseResult] = []
    table = soup.select_one("table.torrent-list")
    if table is None:
        return results
    for row in table.select("tbody tr"):
        title_el = row.select_one("td[colspan] a:not(.comments)") or row.select_one("td:nth-of-type(2) a:last-of-type")
        if title_el is None:
            continue
        title = title_el.get_text(" ", strip=True)
        href = title_el.get("href") or ""
        guid = href if href.startswith("http") else f"{base_url.rstrip('/')}{href}"
        download = None
        magnet = None
        for link in row.select("a"):
            url = link.get("href") or ""
            if url.startswith("magnet:"):
                magnet = url
            elif "/download/" in url:
                download = url if url.startswith("http") else f"{base_url.rstrip('/')}{url}"
        cells = [cell.get_text(" ", strip=True) for cell in row.select("td")]
        size = parse_size(cells[3]) if len(cells) > 3 else None
        seeders = _to_int(cells[5]) if len(cells) > 5 else None
        leechers = _to_int(cells[6]) if len(cells) > 6 else None
        info_hash = None
        if magnet and "btih:" in magnet:
            info_hash = magnet.split("btih:", 1)[1].split("&", 1)[0].lower()
        results.append(
            ReleaseResult(
                guid=guid or title,
                title=title,
                indexer=indexer_name,
                info_hash=info_hash,
                magnet_uri=magnet,
                download_url=download,
                size_bytes=size,
                seeders=seeders,
                leechers=leechers,
            )
        )
    return results


def _to_int(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        return None


class NyaaIndexer(BaseIndexer):
    indexer_type = "nyaa"

    async def search(self, query: SearchQuery) -> list[ReleaseResult]:
        base = (self.record.base_url or "https://nyaa.si").rstrip("/")
        params = {"page": "rss", "q": query.as_text(), "c": "1_0", "f": "0"}
        rss_url = f"{base}/?{urlencode(params)}"
        try:
            response = await self.fetch(rss_url, query=query.as_text())
            results = parse_nyaa_rss(response.body, self.name)
            if results:
                return self.finalize(results, query)
        except HttpClientError:
            results = []
        html_params = {"q": query.as_text(), "c": "1_0", "f": "0"}
        if query.sort_by == "date":
            html_params["s"] = "id"
            html_params["o"] = "desc"
        else:
            html_params["s"] = "seeders"
            html_params["o"] = "desc"
        html_url = f"{base}/?{urlencode(html_params)}"
        response = await self.fetch(html_url, query=query.as_text())
        return self.finalize(parse_nyaa_html(response.body, self.name, base), query)
