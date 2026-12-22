"""Conector Torznab genérico."""

from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from xml.etree import ElementTree as ET

from app.indexers.base import BaseIndexer
from app.indexers.types import ReleaseResult, SearchQuery
from app.indexers.normalize import magnet_from_hash, parse_datetime, parse_size
from app.indexers.rss import parse_generic_rss


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_torznab(xml_text: str, indexer_name: str = "Torznab") -> list[ReleaseResult]:
    results = parse_generic_rss(xml_text, indexer_name)
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return results
    by_guid = {item.guid: item for item in results}
    rebuilt: list[ReleaseResult] = []
    for node in root.iter():
        if _local(node.tag) != "item":
            continue
        title = ""
        guid = ""
        attrs: dict[str, str] = {}
        enclosure = None
        size = None
        published = None
        download = None
        for child in list(node):
            name = _local(child.tag)
            if name == "title":
                title = (child.text or "").strip()
            elif name == "guid":
                guid = (child.text or "").strip()
            elif name == "link":
                download = (child.text or "").strip() or download
            elif name == "pubDate":
                published = child.text
            elif name == "enclosure":
                enclosure = child.attrib.get("url")
                size = child.attrib.get("length") or size
            elif name == "attr":
                key = child.attrib.get("name", "").lower()
                attrs[key] = child.attrib.get("value", "")
        if not title:
            continue
        info_hash = attrs.get("infohash") or attrs.get("info_hash")
        magnet = attrs.get("magneturl") or attrs.get("magnet")
        if not magnet and info_hash:
            magnet = magnet_from_hash(info_hash, title)
        rebuilt.append(
            ReleaseResult(
                guid=guid or enclosure or title,
                title=title,
                indexer=indexer_name,
                info_hash=info_hash.lower() if info_hash else None,
                magnet_uri=magnet,
                download_url=enclosure or download,
                size_bytes=parse_size(attrs.get("size") or size),
                seeders=_to_int(attrs.get("seeders")),
                leechers=_to_int(attrs.get("peers") or attrs.get("leechers")),
                published_at=parse_datetime(published),
            )
        )
    return rebuilt or list(by_guid.values())


def _to_int(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def build_torznab_url(
    base_url: str,
    query: SearchQuery,
    api_key: str | None,
    extra_params: str | None,
    categories: str | None,
    passkey: str | None = None,
) -> str:
    parsed = urlparse(base_url)
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    params.setdefault("t", "search")
    if query.as_text():
        params["q"] = query.as_text()
    if api_key:
        params["apikey"] = api_key
    if passkey:
        params.setdefault("passkey", passkey)
    if categories:
        try:
            loaded = json.loads(categories)
            if isinstance(loaded, list):
                params["cat"] = ",".join(str(item) for item in loaded)
            else:
                params["cat"] = str(loaded)
        except json.JSONDecodeError:
            params["cat"] = categories
    if extra_params:
        try:
            extra = json.loads(extra_params)
            if isinstance(extra, dict):
                params.update({str(k): str(v) for k, v in extra.items()})
        except json.JSONDecodeError:
            params.update(dict(parse_qsl(extra_params)))
    return urlunparse(parsed._replace(query=urlencode(params)))


class TorznabIndexer(BaseIndexer):
    indexer_type = "torznab"

    async def search(self, query: SearchQuery) -> list[ReleaseResult]:
        url = build_torznab_url(
            self.record.base_url,
            query,
            self.record.api_key,
            self.record.extra_params,
            self.record.categories,
            getattr(self.record, "passkey", None),
        )
        response = await self.fetch(url, query=query.as_text())
        return self.finalize(parse_torznab(response.body, self.name), query)
