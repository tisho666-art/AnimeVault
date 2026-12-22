"""Caché SQLite de metadatos y descarga de carátulas."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import aiohttp
from sqlalchemy.orm import Session

from app.config import get_env_settings
from app.db.models import Anime, AnimeAlias, LibraryItem, ListImport, ListImportItem
from app.metadata.anidb import AniDbClient, AniDbError, anidb_client_name
from app.metadata.anilist import AniListClient, AniListError
from app.metadata.mal import MalClient, MalError
from app.metadata.tmdb import TmdbClient, TmdbError, tmdb_api_key
from app.services.settings import SettingsService
from app.timeutil import utcnow_iso

PROVIDERS = ("anilist", "mal", "anidb", "tmdb")


def provider_notice(settings: SettingsService, provider: str | None = None) -> str | None:
    chosen = (provider or settings.get("metadata_provider") or "anilist").lower()
    if chosen == "tmdb" and not tmdb_api_key(settings):
        return "TMDB necesita una API key. Mientras no la configures, AnimeVault usa AniList."
    if chosen == "anidb" and not anidb_client_name(settings):
        return "AniDB necesita un cliente registrado (ANIDB_CLIENT). Mientras no lo configures, AnimeVault usa AniList."
    if chosen == "mal" and settings.get("mal_api_mode") == "mal_v2" and not (settings.get("mal_client_id") or "").strip():
        return "MAL API v2 necesita Client ID. Mientras tanto se usa Jikan o AniList."
    if chosen in {"anidb", "tmdb"}:
        return "AniDB y TMDB no publican listas de usuario. La importación de watchlist usa AniList o MAL."
    return None


class MetadataService:
    def __init__(self, session: Session, http: aiohttp.ClientSession, settings: SettingsService) -> None:
        self.session = session
        self.http = http
        self.settings = settings
        self.anilist = AniListClient(http)
        self.mal = MalClient(http, settings)
        self.anidb = AniDbClient(http, settings)
        self.tmdb = TmdbClient(http, settings)
        self.last_notice: str | None = None
        self.last_provider: str = "anilist"

    def _configured(self, provider: str) -> bool:
        if provider == "tmdb":
            return self.tmdb.configured()
        if provider == "anidb":
            return self.anidb.configured()
        return provider in {"anilist", "mal"}

    def resolve_provider(self, provider: str | None = None) -> tuple[str, str | None]:
        chosen = (provider or self.settings.get("metadata_provider") or "anilist").lower()
        if chosen not in PROVIDERS:
            chosen = "anilist"
        notice = provider_notice(self.settings, chosen)
        if self._configured(chosen):
            return chosen, notice if chosen in {"anidb", "tmdb"} else None
        fallback = "anilist"
        return fallback, notice or f"{chosen} no está configurado. Se usa AniList."

    async def _search_provider(self, provider: str, title: str) -> list[dict[str, Any]]:
        if provider == "mal":
            return await self.mal.search(title)
        if provider == "tmdb":
            return await self.tmdb.search(title)
        if provider == "anidb":
            return await self.anidb.search(title)
        return await self.anilist.search(title)

    async def search(self, title: str, provider: str | None = None) -> list[dict[str, Any]]:
        chosen, notice = self.resolve_provider(provider)
        self.last_provider = chosen
        self.last_notice = notice
        try:
            results = await self._search_provider(chosen, title)
        except (AniListError, MalError, AniDbError, TmdbError) as exc:
            if chosen != "anilist":
                self.last_notice = f"{exc} Se usa AniList."
                self.last_provider = "anilist"
                results = await self.anilist.search(title)
            else:
                raise
        cached = [self.upsert(item).id for item in results]
        self.session.flush()
        payload = []
        for item, anime_id in zip(results, cached, strict=True):
            row = dict(item)
            row["id"] = anime_id
            payload.append(row)
        return payload

    def upsert(self, item: dict[str, Any]) -> Anime:
        now = utcnow_iso()
        row = None
        if item.get("anilist_id"):
            row = self.session.query(Anime).filter(Anime.anilist_id == item["anilist_id"]).one_or_none()
        if row is None and item.get("mal_id"):
            row = self.session.query(Anime).filter(Anime.mal_id == item["mal_id"]).one_or_none()
        if row is None and item.get("anidb_id"):
            row = self.session.query(Anime).filter(Anime.anidb_id == item["anidb_id"]).one_or_none()
        if row is None and item.get("tmdb_id"):
            row = self.session.query(Anime).filter(Anime.tmdb_id == item["tmdb_id"]).one_or_none()
        if row is None:
            row = Anime(
                title_official=item.get("title_official") or "Unknown",
                metadata_source=item.get("metadata_source") or "anilist",
                created_at=now,
                updated_at=now,
            )
            self.session.add(row)
        for field in (
            "anilist_id",
            "mal_id",
            "anidb_id",
            "tmdb_id",
            "title_official",
            "title_romaji",
            "title_english",
            "title_native",
            "format",
            "status",
            "season",
            "season_year",
            "episode_count",
            "synopsis",
            "cover_url",
            "banner_url",
            "metadata_source",
        ):
            if item.get(field) not in (None, ""):
                setattr(row, field, item[field])
        row.metadata_synced_at = now
        row.updated_at = now
        self.session.flush()
        existing = {alias.alias for alias in row.aliases}
        for alias in item.get("aliases") or []:
            name = alias.get("alias")
            if not name or name in existing:
                continue
            self.session.add(
                AnimeAlias(
                    anime_id=row.id,
                    alias=name,
                    language=alias.get("language"),
                    source=alias.get("source"),
                )
            )
            existing.add(name)
        self.session.flush()
        return row

    async def cache_images(self, anime: Anime) -> None:
        env = get_env_settings()
        covers = env.data_dir / "covers"
        banners = env.data_dir / "banners"
        covers.mkdir(parents=True, exist_ok=True)
        banners.mkdir(parents=True, exist_ok=True)
        if anime.cover_url:
            path = await self._download(anime.cover_url, covers / f"{anime.id}.jpg")
            if path:
                anime.cover_cache_path = str(path)
        if anime.banner_url:
            path = await self._download(anime.banner_url, banners / f"{anime.id}.jpg")
            if path:
                anime.banner_cache_path = str(path)
        self.session.flush()

    async def _download(self, url: str, dest: Path) -> Path | None:
        try:
            async with self.http.get(url, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                if resp.status >= 400:
                    return None
                dest.write_bytes(await resp.read())
                return dest
        except aiohttp.ClientError:
            return None

    def resolve_list_source(self, source: str | None = None) -> tuple[str, str | None]:
        chosen = (source or self.settings.get("metadata_provider") or "anilist").lower()
        if chosen in {"anilist", "mal"}:
            return chosen, None
        fallback = "anilist"
        if (self.settings.get("mal_username") or "").strip() and not (self.settings.get("anilist_username") or "").strip():
            fallback = "mal"
        return fallback, (
            f"{chosen.upper()} no ofrece importación de listas. Se usa {fallback.upper()}."
        )

    async def import_list(self, source: str, list_status: str, username: str) -> dict[str, Any]:
        source, notice = self.resolve_list_source(source)
        now = utcnow_iso()
        record = ListImport(
            source=source,
            list_status=list_status,
            remote_username=username,
            status="running",
            started_at=now,
        )
        self.session.add(record)
        self.session.flush()
        imported = 0
        skipped = 0
        try:
            if source == "anilist":
                status = "CURRENT" if list_status == "currently_watching" else "PLANNING"
                entries = await self.anilist.user_list(username, status)
            else:
                entries = await self.mal.user_list(username, list_status)
            preferred = (self.settings.get("preferred_audio_subs") or "LAT").strip() or "LAT"
            for entry in entries:
                anime = self.upsert(entry)
                existing = (
                    self.session.query(LibraryItem).filter(LibraryItem.anime_id == anime.id).one_or_none()
                )
                if existing:
                    skipped += 1
                    result = "already_present"
                    library_id = existing.id
                else:
                    item = LibraryItem(
                        anime_id=anime.id,
                        monitored=1,
                        preferred_audio_subs=preferred,
                        imported_from=source,
                        remote_list_status=entry.get("remote_list_status"),
                        added_at=utcnow_iso(),
                        updated_at=utcnow_iso(),
                    )
                    self.session.add(item)
                    self.session.flush()
                    imported += 1
                    result = "imported"
                    library_id = item.id
                self.session.add(
                    ListImportItem(
                        list_import_id=record.id,
                        anilist_id=anime.anilist_id,
                        mal_id=anime.mal_id,
                        anime_id=anime.id,
                        library_item_id=library_id,
                        result=result,
                    )
                )
            record.status = "success"
            record.imported_count = imported
            record.skipped_count = skipped
            record.finished_at = utcnow_iso()
        except (AniListError, MalError) as exc:
            record.status = "error"
            record.error_message = str(exc)
            record.finished_at = utcnow_iso()
            raise
        self.session.flush()
        return {
            "id": record.id,
            "imported": imported,
            "skipped": skipped,
            "status": record.status,
            "source": source,
            "notice": notice,
        }
