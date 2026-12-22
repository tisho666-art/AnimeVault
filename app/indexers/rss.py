"""Conector RSS genérico."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from app.indexers.base import BaseIndexer
from app.indexers.types import ReleaseResult, SearchQuery
from app.indexers.normalize import magnet_from_hash, parse_datetime, parse_size


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_generic_rss(xml_text: str, indexer_name: str = "RSS") -> list[ReleaseResult]:
    results: list[ReleaseResult] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return results
    for item in root.iter():
        if _local(item.tag) not in {"item", "entry"}:
            continue
        fields: dict[str, str] = {}
        enclosure = None
        for child in list(item):
            name = _local(child.tag)
            if name == "enclosure":
                enclosure = child.attrib.get("url")
                if child.attrib.get("length"):
                    fields["size"] = child.attrib["length"]
            elif name == "link" and child.attrib.get("href"):
                fields["link"] = child.attrib["href"]
            else:
                text = (child.text or "").strip()
                if text:
                    fields[name] = text
                for attr_key, attr_val in child.attrib.items():
                    fields[f"{name}:{attr_key}"] = attr_val
        title = fields.get("title") or ""
        if not title:
            continue
        info_hash = (
            fields.get("infoHash")
            or fields.get("infohash")
            or fields.get("attr:infohash")
            or None
        )
        magnet = fields.get("magneturl") or fields.get("magnet")
        download = enclosure or fields.get("link")
        if magnet is None and info_hash:
            magnet = magnet_from_hash(info_hash, title)
        results.append(
            ReleaseResult(
                guid=fields.get("guid") or fields.get("id") or download or title,
                title=title,
                indexer=indexer_name,
                info_hash=info_hash.lower() if info_hash else None,
                magnet_uri=magnet,
                download_url=download,
                size_bytes=parse_size(fields.get("size") or fields.get("length")),
                seeders=_to_int(fields.get("seeders") or fields.get("seeds")),
                leechers=_to_int(fields.get("leechers") or fields.get("peers")),
                published_at=parse_datetime(fields.get("pubDate") or fields.get("updated") or fields.get("published")),
            )
        )
    return results


def _to_int(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def build_rss_url(base_url: str, query: SearchQuery, extra_params: str | None) -> str:
    parsed = urlparse(base_url)
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    if extra_params:
        try:
            extra = json.loads(extra_params)
            if isinstance(extra, dict):
                params.update({str(k): str(v) for k, v in extra.items()})
        except json.JSONDecodeError:
            params.update(dict(parse_qsl(extra_params, keep_blank_values=True)))
    if query.as_text():
        params.setdefault("q", query.as_text())
    return urlunparse(parsed._replace(query=urlencode(params)))


class RssIndexer(BaseIndexer):
    indexer_type = "rss"

    async def search(self, query: SearchQuery) -> list[ReleaseResult]:
        url = build_rss_url(self.record.base_url, query, self.record.extra_params)
        response = await self.fetch(url, query=query.as_text())
        return self.finalize(parse_generic_rss(response.body, self.name), query)
