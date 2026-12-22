"""Alta, reglas y progreso de la watchlist local."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.db.models import Anime, DownloadJob, LibraryItem, MediaFile, ModuleLog
from app.library.parser import parse_release_name
from app.scheduler.rules import SeriesRules, dump_word_list, parse_word_list
from app.timeutil import utcnow_iso

STATUS_ES = {
    "RELEASING": "En emisión",
    "FINISHED": "Finalizado",
    "NOT_YET_RELEASED": "Aún no emitido",
    "CANCELLED": "Cancelado",
    "HIATUS": "En pausa",
    "Currently Airing": "En emisión",
    "Finished Airing": "Finalizado",
    "Not yet aired": "Aún no emitido",
}


def airing_status_label(status: str | None) -> str:
    if not status:
        return "Desconocido"
    return STATUS_ES.get(status, status)


def _json_or_none(values: list[str] | str | None) -> str | None:
    return dump_word_list(values)


class WatchlistService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_item(self, item_id: int) -> LibraryItem | None:
        return self.session.get(LibraryItem, item_id)

    def add(
        self,
        anime_id: int,
        *,
        monitored: bool = True,
        preferred_resolution: str | None = None,
        allowed_groups: list[str] | str | None = None,
        blocked_groups: list[str] | str | None = None,
        required_words: list[str] | str | None = None,
        excluded_words: list[str] | str | None = None,
        preferred_audio_subs: str | None = None,
        imported_from: str | None = None,
    ) -> LibraryItem:
        anime = self.session.get(Anime, anime_id)
        if anime is None:
            raise ValueError("Anime no encontrado")
        existing = self.session.query(LibraryItem).filter(LibraryItem.anime_id == anime_id).one_or_none()
        now = utcnow_iso()
        if existing is not None:
            existing.monitored = 1 if monitored else 0
            existing.updated_at = now
            self.session.flush()
            return existing
        item = LibraryItem(
            anime_id=anime_id,
            monitored=1 if monitored else 0,
            preferred_resolution=preferred_resolution or None,
            allowed_groups=_json_or_none(allowed_groups),
            blocked_groups=_json_or_none(blocked_groups),
            required_words=_json_or_none(required_words),
            excluded_words=_json_or_none(excluded_words),
            preferred_audio_subs=(preferred_audio_subs or "").strip() or "LAT",
            imported_from=imported_from,
            added_at=now,
            updated_at=now,
        )
        self.session.add(item)
        self.session.flush()
        return item

    def update(self, item_id: int, values: dict[str, Any]) -> LibraryItem:
        item = self.get_item(item_id)
        if item is None:
            raise ValueError("Entrada de watchlist no encontrada")
        if "monitored" in values:
            item.monitored = 1 if values["monitored"] else 0
        if "preferred_resolution" in values:
            item.preferred_resolution = (values.get("preferred_resolution") or "").strip() or None
        if "preferred_audio_subs" in values:
            item.preferred_audio_subs = (values.get("preferred_audio_subs") or "").strip() or None
        for field in ("allowed_groups", "blocked_groups", "required_words", "excluded_words"):
            if field in values:
                setattr(item, field, _json_or_none(values.get(field)))
        if "library_season" in values and values["library_season"] not in (None, ""):
            item.library_season = int(values["library_season"])
        if "transfer_mode" in values:
            item.transfer_mode = (values.get("transfer_mode") or "").strip() or None
        item.updated_at = utcnow_iso()
        self.session.flush()
        return item

    def delete(self, item_id: int) -> None:
        item = self.get_item(item_id)
        if item is None:
            raise ValueError("Entrada de watchlist no encontrada")
        self.session.delete(item)
        self.session.flush()

    def imported_episodes(self, anime_id: int) -> set[int]:
        found: set[int] = set()
        for media in self.session.query(MediaFile).filter(MediaFile.anime_id == anime_id).all():
            parsed = parse_release_name(media.library_path)
            if parsed.episode:
                found.add(parsed.episode)
            elif parsed.absolute_episode:
                found.add(parsed.absolute_episode)
        return found

    def queued_episodes(self, anime_id: int) -> set[int]:
        found: set[int] = set()
        jobs = (
            self.session.query(DownloadJob)
            .filter(
                DownloadJob.anime_id == anime_id,
                DownloadJob.status.notin_(("failed", "removed")),
            )
            .all()
        )
        for job in jobs:
            parsed = parse_release_name(job.release_title)
            if parsed.is_batch:
                start = parsed.episode or 1
                end = parsed.episode_end or start
                found.update(range(start, end + 1))
            elif parsed.episode:
                found.add(parsed.episode)
        return found

    def serialize(self, item: LibraryItem, include_logs: bool = False) -> dict[str, Any]:
        anime = self.session.get(Anime, item.anime_id)
        imported = self.imported_episodes(item.anime_id)
        total = anime.episode_count if anime else None
        rules = SeriesRules.from_library_item(item)
        payload: dict[str, Any] = {
            "id": item.id,
            "anime_id": item.anime_id,
            "title": anime.title_official if anime else None,
            "title_romaji": anime.title_romaji if anime else None,
            "title_english": anime.title_english if anime else None,
            "monitored": bool(item.monitored),
            "preferred_resolution": item.preferred_resolution,
            "allowed_groups": rules.allowed_groups,
            "blocked_groups": rules.blocked_groups,
            "required_words": rules.required_words,
            "excluded_words": rules.excluded_words,
            "preferred_audio_subs": item.preferred_audio_subs or "LAT",
            "library_season": item.library_season,
            "status": anime.status if anime else None,
            "status_label": airing_status_label(anime.status if anime else None),
            "cover_url": anime.cover_url if anime else None,
            "cover_cache_path": anime.cover_cache_path if anime else None,
            "episode_count": total,
            "imported_count": len(imported),
            "imported_episodes": sorted(imported),
            "format": anime.format if anime else None,
            "season_year": anime.season_year if anime else None,
            "last_search_at": item.last_search_at,
            "synopsis": anime.synopsis if anime else None,
        }
        if include_logs:
            payload["match_logs"] = self.match_logs(item.id, anime.title_official if anime else None)
        return payload

    def list_items(self, include_logs: bool = False) -> list[dict[str, Any]]:
        rows = self.session.query(LibraryItem).order_by(LibraryItem.id.desc()).all()
        return [self.serialize(item, include_logs=include_logs) for item in rows]

    def match_logs(self, library_item_id: int, title: str | None, limit: int = 12) -> list[dict[str, Any]]:
        rows = (
            self.session.query(ModuleLog)
            .filter(ModuleLog.module == "scheduler")
            .order_by(ModuleLog.id.desc())
            .limit(200)
            .all()
        )
        matched: list[dict[str, Any]] = []
        needle = (title or "").lower()
        for row in rows:
            details = row.details_json or ""
            message = row.message or ""
            if f'"library_item_id": {library_item_id}' in details or f'"library_item_id":{library_item_id}' in details:
                matched.append(_log_payload(row))
            elif needle and needle in message.lower():
                matched.append(_log_payload(row))
            if len(matched) >= limit:
                break
        return matched


def _log_payload(row: ModuleLog) -> dict[str, Any]:
    return {
        "id": row.id,
        "level": row.level,
        "message": row.message,
        "created_at": row.created_at,
        "details_json": row.details_json,
    }


def rules_from_form(form: dict[str, Any]) -> dict[str, Any]:
    return {
        "monitored": str(form.get("monitored") or "").lower() in {"1", "true", "on", "yes", "si", "sí"},
        "preferred_resolution": form.get("preferred_resolution") or "",
        "preferred_audio_subs": form.get("preferred_audio_subs") or "",
        "allowed_groups": parse_word_list(form.get("allowed_groups")),
        "blocked_groups": parse_word_list(form.get("blocked_groups")),
        "required_words": parse_word_list(form.get("required_words")),
        "excluded_words": parse_word_list(form.get("excluded_words")),
        "library_season": form.get("library_season") or 1,
        "transfer_mode": form.get("transfer_mode") or "",
    }
