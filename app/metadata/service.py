"""Caché SQLite de metadatos y descarga de carátulas."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import aiohttp
from sqlalchemy.orm import Session

from app.config import get_env_settings
from app.db.models import Anime, AnimeAlias, LibraryItem, ListImport, ListImportItem
from app.metadata.anilist import AniListClient, AniListError
from app.metadata.mal import MalClient, MalError
from app.services.settings import SettingsService
from app.timeutil import utcnow_iso


class MetadataService:
    def __init__(self, session: Session, http: aiohttp.ClientSession, settings: SettingsService) -> None:
        self.session = session
        self.http = http
        self.settings = settings
        self.anilist = AniListClient(http)
        self.mal = MalClient(http, settings)

    async def search(self, title: str, provider: str | None = None) -> list[dict[str, Any]]:
        provider = (provider or self.settings.get("metadata_provider") or "anilist").lower()
        if provider == "mal":
            results = await self.mal.search(title)
        else:
            results = await self.anilist.search(title)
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

    async def import_list(self, source: str, list_status: str, username: str) -> dict[str, Any]:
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
        }
