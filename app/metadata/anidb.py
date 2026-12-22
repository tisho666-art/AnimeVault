"""AniDB por el volcado oficial de títulos y la HTTP API. Sin scraping HTML."""

from __future__ import annotations

import gzip
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element

import aiohttp

from app.config import get_env_settings
from app.services.settings import SettingsService

TITLES_URL = "https://anidb.net/api/anime-titles.xml.gz"
HTTP_API = "http://api.anidb.net:9001/httpapi"
CDN = "https://cdn.anidb.net/images/main"


class AniDbError(Exception):
    pass


def anidb_client_name(settings: SettingsService) -> str:
    stored = (settings.get("anidb_client") or "").strip()
    if stored:
        return stored
    return (settings.env.anidb_client or "").strip()


def anidb_client_ver(settings: SettingsService) -> str:
    stored = (settings.get("anidb_clientver") or "").strip()
    if stored:
        return stored
    return (settings.env.anidb_clientver or "").strip() or "1"


def _cache_path() -> Path:
    return get_env_settings().data_dir / "anidb-titles.xml"


def _titles_from_xml(xml_text: str) -> list[dict[str, Any]]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise AniDbError("El volcado oficial de títulos de AniDB no es XML válido.") from exc
    items: list[dict[str, Any]] = []
    for anime in root.findall("anime"):
        aid = anime.attrib.get("aid")
        if not aid:
            continue
        titles: dict[str, str] = {}
        aliases = []
        for node in anime.findall("title"):
            value = (node.text or "").strip()
            if not value:
                continue
            lang = node.attrib.get("{http://www.w3.org/XML/1998/namespace}lang") or node.attrib.get("lang")
            kind = node.attrib.get("type")
            aliases.append({"alias": value, "language": lang, "source": "anidb"})
            if kind == "main" and "main" not in titles:
                titles["main"] = value
            if lang in {"en", "x-jat", "ja"} and lang not in titles:
                titles[lang] = value
        official = titles.get("en") or titles.get("main") or titles.get("x-jat") or titles.get("ja") or f"AniDB {aid}"
        items.append(
            {
                "anidb_id": int(aid),
                "title_official": official,
                "title_romaji": titles.get("x-jat") or titles.get("main"),
                "title_english": titles.get("en"),
                "title_native": titles.get("ja"),
                "metadata_source": "anidb",
                "aliases": aliases,
                "search_blob": " ".join(alias["alias"] for alias in aliases).lower(),
            }
        )
    return items


class AniDbClient:
    def __init__(self, http: aiohttp.ClientSession, settings: SettingsService) -> None:
        self.http = http
        self.settings = settings
        self._titles: list[dict[str, Any]] | None = None

    def configured(self) -> bool:
        return bool(anidb_client_name(self.settings))

    async def _ensure_titles(self) -> list[dict[str, Any]]:
        if self._titles is not None:
            return self._titles
        path = _cache_path()
        xml_text = ""
        if path.is_file() and path.stat().st_size > 0:
            xml_text = path.read_text(encoding="utf-8", errors="replace")
        else:
            try:
                async with self.http.get(
                    TITLES_URL,
                    headers={"User-Agent": "AnimeVault/0.3"},
                    timeout=aiohttp.ClientTimeout(total=40),
                ) as resp:
                    if resp.status >= 400:
                        raise AniDbError(f"AniDB títulos HTTP {resp.status}")
                    raw = await resp.read()
            except aiohttp.ClientError as exc:
                raise AniDbError(f"No se pudo descargar el volcado oficial de AniDB: {exc}") from exc
            try:
                xml_text = gzip.decompress(raw).decode("utf-8", errors="replace")
            except OSError:
                xml_text = raw.decode("utf-8", errors="replace")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(xml_text, encoding="utf-8")
        self._titles = _titles_from_xml(xml_text)
        return self._titles

    async def _anime(self, anidb_id: int) -> Element:
        client = anidb_client_name(self.settings)
        if not client:
            raise AniDbError(
                "AniDB necesita un cliente registrado (ANIDB_CLIENT). Sin ese dato no se pueden pedir fichas ni carátulas."
            )
        params = {
            "request": "anime",
            "client": client,
            "clientver": anidb_client_ver(self.settings),
            "protover": "1",
            "aid": str(anidb_id),
        }
        try:
            async with self.http.get(
                HTTP_API,
                params=params,
                headers={"User-Agent": "AnimeVault/0.3"},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                body = await resp.text(errors="replace")
                if resp.status >= 400:
                    raise AniDbError(f"AniDB HTTP {resp.status}")
        except aiohttp.ClientError as exc:
            raise AniDbError(f"AniDB no disponible: {exc}") from exc
        try:
            root = ET.fromstring(body)
        except ET.ParseError as exc:
            raise AniDbError("AniDB devolvió XML inválido.") from exc
        error = root.find("error")
        if error is not None:
            raise AniDbError((error.text or "Error de AniDB").strip())
        return root

    def _from_api(self, root: Element, fallback: dict[str, Any]) -> dict[str, Any]:
        item = dict(fallback)
        picture = (root.findtext("picture") or "").strip()
        if picture:
            item["cover_url"] = f"{CDN}/{picture}"
        episodes = root.findtext("episodecount")
        if episodes and str(episodes).isdigit():
            item["episode_count"] = int(episodes)
        item["synopsis"] = (root.findtext("description") or item.get("synopsis") or None)
        start = root.findtext("startdate") or ""
        if len(start) >= 4 and start[:4].isdigit():
            item["season_year"] = int(start[:4])
        item["format"] = (root.findtext("type") or None)
        return item

    async def search(self, title: str, limit: int = 8) -> list[dict[str, Any]]:
        if not self.configured():
            raise AniDbError(
                "AniDB necesita un cliente registrado (ANIDB_CLIENT). Configúralo para usar esta biblioteca."
            )
        needle = title.strip().lower()
        titles = await self._ensure_titles()
        hits = [item for item in titles if needle in item.get("search_blob", "")]
        hits.sort(key=lambda item: (0 if (item.get("title_official") or "").lower().startswith(needle) else 1, item["anidb_id"]))
        results: list[dict[str, Any]] = []
        for item in hits[:limit]:
            payload = {key: value for key, value in item.items() if key != "search_blob"}
            try:
                root = await self._anime(int(item["anidb_id"]))
                payload = self._from_api(root, payload)
            except AniDbError:
                pass
            results.append(payload)
        return results
