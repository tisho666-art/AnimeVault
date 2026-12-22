"""Búsqueda periódica de la watchlist, envío a qBittorrent e importación."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import aiohttp
from sqlalchemy.orm import Session

from app.db.models import Anime, AnimeAlias, DownloadJob, LibraryItem
from app.downloaders.qbittorrent import QBittorrentError
from app.indexers.http import HttpClient
from app.indexers.search import search_indexers
from app.indexers.types import SearchQuery
from app.library.importer import ImportError_, import_video, iter_video_files
from app.library.language import language_score
from app.library.parser import parse_release_name
from app.media_servers.debounce import LibraryRefreshService
from app.notify import telegram as telegram_notify
from app.scheduler.dedup import duplicate_reason, is_duplicate_release
from app.scheduler.rules import SeriesRules, evaluate_release
from app.services.downloads import DownloadService
from app.services.logs import write_module_log
from app.services.settings import SettingsService
from app.services.watchlist import WatchlistService
from app.timeutil import utcnow_iso


def search_titles_for(session: Session, anime: Anime) -> list[str]:
    titles: list[str] = []
    for value in (anime.title_romaji, anime.title_english, anime.title_official, anime.title_native):
        text = (value or "").strip()
        if text and text not in titles:
            titles.append(text)
    aliases = session.query(AnimeAlias).filter(AnimeAlias.anime_id == anime.id).all()
    for alias in aliases:
        text = (alias.alias or "").strip()
        if text and text not in titles:
            titles.append(text)
    return titles[:4]


def _release_extra(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "resolution": item.get("resolution"),
        "release_group": item.get("release_group"),
        "audio_subs": item.get("audio_subs"),
    }


def pick_best_release(candidates: list[dict[str, Any]], rules: SeriesRules) -> dict[str, Any] | None:
    if not candidates:
        return None
    preferred = (rules.preferred_resolution or "").lower()
    audio_pref = rules.preferred_audio_subs or "LAT"

    def score(item: dict[str, Any]) -> tuple[int, int, int, int]:
        resolution = str(item.get("resolution") or "").lower()
        preferred_hit = 1 if preferred and resolution == preferred else 0
        lang = language_score(item.get("audio_subs") or parse_release_name(item.get("title") or "").audio_subs, audio_pref)
        seeders = int(item.get("seeders") or 0)
        batch_penalty = 0 if not parse_release_name(item.get("title") or "").is_batch else -1
        return (lang, preferred_hit, seeders, batch_penalty)

    return sorted(candidates, key=score, reverse=True)[0]


def episode_already_covered(
    watchlist: WatchlistService,
    anime_id: int,
    title: str,
) -> bool:
    parsed = parse_release_name(title)
    imported = watchlist.imported_episodes(anime_id)
    queued = watchlist.queued_episodes(anime_id)
    covered = imported | queued
    if parsed.is_batch:
        start = parsed.episode or 1
        end = parsed.episode_end or start
        needed = set(range(start, end + 1))
        return bool(needed) and needed.issubset(covered)
    if parsed.episode is None:
        return False
    return parsed.episode in covered


async def scan_watchlist(
    session: Session,
    http: aiohttp.ClientSession,
    settings: SettingsService,
    *,
    library_item_id: int | None = None,
) -> dict[str, Any]:
    watchlist = WatchlistService(session)
    indexer_http = HttpClient(http, session, settings)
    query = session.query(LibraryItem).filter(LibraryItem.monitored == 1)
    if library_item_id is not None:
        query = session.query(LibraryItem).filter(LibraryItem.id == library_item_id)
    items = query.all()
    grabbed = 0
    skipped = 0
    matched = 0
    errors: list[str] = []
    for item in items:
        anime = session.get(Anime, item.anime_id)
        if anime is None:
            continue
        rules = SeriesRules.from_library_item(item)
        titles = search_titles_for(session, anime)
        if not titles:
            continue
        results: list[dict[str, Any]] = []
        seen_guids: set[str] = set()
        search_errors: list[str] = []
        for title in titles[:2]:
            payload = await search_indexers(
                session,
                indexer_http,
                SearchQuery(
                    title=title,
                    resolution=rules.preferred_resolution or "",
                    audio_subs="",
                    sort_by="seeders",
                    language_preference=rules.preferred_audio_subs or "LAT",
                ),
                use_cache=False,
            )
            for err in payload.get("errors") or []:
                search_errors.append(f"{err.get('indexer')}: {err.get('error')}")
            for row in payload.get("results") or []:
                guid = f"{row.get('indexer_id')}:{row.get('guid')}"
                if guid in seen_guids:
                    continue
                seen_guids.add(guid)
                results.append(row)
        accepted: list[dict[str, Any]] = []
        rejected_samples: list[str] = []
        for row in results:
            title = row.get("title") or ""
            decision = evaluate_release(title, rules, _release_extra(row))
            if not decision.accepted:
                if len(rejected_samples) < 5:
                    rejected_samples.append(f"{title}: {', '.join(decision.reasons)}")
                continue
            if is_duplicate_release(session, info_hash=row.get("info_hash"), release_title=title):
                skipped += 1
                continue
            if episode_already_covered(watchlist, anime.id, title):
                skipped += 1
                continue
            accepted.append(row)
        matched += len(accepted)
        chosen = pick_best_release(accepted, rules)
        item.last_search_at = utcnow_iso()
        item.updated_at = utcnow_iso()
        details = {
            "library_item_id": item.id,
            "anime_id": anime.id,
            "candidates": len(results),
            "accepted": len(accepted),
            "rejected_samples": rejected_samples,
            "search_errors": search_errors[:5],
        }
        if chosen is None:
            write_module_log(
                session,
                "scheduler",
                f"{anime.title_official}: sin releases nuevas que cumplan las reglas",
                details=details,
            )
            continue
        title = chosen.get("title") or ""
        reason = duplicate_reason(session, info_hash=chosen.get("info_hash"), release_title=title)
        if reason:
            skipped += 1
            write_module_log(
                session,
                "scheduler",
                f"{anime.title_official}: omitido por duplicado ({reason})",
                "warning",
                details=details,
            )
            continue
        try:
            result = await DownloadService(session, http, settings).grab(
                release_title=title,
                magnet_uri=chosen.get("magnet_uri"),
                torrent_url=chosen.get("download_url"),
                info_hash=chosen.get("info_hash"),
                indexer_id=chosen.get("indexer_id"),
                anime_id=anime.id,
                library_item_id=item.id,
            )
        except QBittorrentError as exc:
            errors.append(str(exc))
            write_module_log(session, "scheduler", f"{anime.title_official}: {exc}", "error", details=details)
            await telegram_notify.telegram_service.notify("critical_error", f"Watchlist: no se pudo enviar {title}: {exc}")
            continue
        if result.get("status") == "duplicate":
            skipped += 1
            write_module_log(
                session,
                "scheduler",
                f"{anime.title_official}: duplicado al enviar {title}",
                "warning",
                details=details,
            )
            continue
        grabbed += 1
        details["release_title"] = title
        details["job_id"] = result.get("job_id")
        write_module_log(
            session,
            "scheduler",
            f"{anime.title_official}: enviado {title}",
            details=details,
        )
        await telegram_notify.telegram_service.notify("episode_sent", f"Nuevo episodio enviado: {title}")
    session.flush()
    return {
        "series": len(items),
        "matched": matched,
        "grabbed": grabbed,
        "skipped": skipped,
        "errors": errors,
    }


def _job_source_path(job: DownloadJob, torrent: dict[str, Any] | None, settings: SettingsService) -> Path | None:
    candidates: list[Path] = []
    if torrent:
        for key in ("content_path", "save_path"):
            value = torrent.get(key)
            if value:
                path = Path(str(value))
                candidates.append(path)
                name = torrent.get("name")
                if name and path.is_dir():
                    candidates.append(path / str(name))
    if job.save_path:
        save = Path(job.save_path)
        candidates.append(save)
        candidates.append(save / job.release_title)
    downloads = Path(settings.get("downloads_dir") or "/data/downloads")
    candidates.append(downloads / job.release_title)
    candidates.append(downloads)
    for path in candidates:
        if path.exists():
            videos = iter_video_files(path)
            if videos:
                return path
    return None


async def import_completed_jobs(
    session: Session,
    http: aiohttp.ClientSession,
    settings: SettingsService,
    refresh: LibraryRefreshService | None,
) -> dict[str, Any]:
    service = DownloadService(session, http, settings)
    try:
        torrents = await service.panel()
    except QBittorrentError as exc:
        write_module_log(session, "qbittorrent", str(exc), "error")
        return {"imported": 0, "error": str(exc)}
    by_hash = {str(item.get("hash") or "").lower(): item for item in torrents}
    imported = 0
    jobs = (
        session.query(DownloadJob)
        .filter(DownloadJob.status.in_(("completed", "downloading", "queued", "importing")))
        .all()
    )
    for job in jobs:
        torrent = None
        if job.qbit_hash:
            torrent = by_hash.get(job.qbit_hash.lower())
        if torrent is None and job.info_hash:
            torrent = by_hash.get(job.info_hash.lower())
        progress = float((torrent or {}).get("progress") or job.progress or 0)
        state = str((torrent or {}).get("state") or "")
        complete = progress >= 1 or state.lower() in {"uploading", "stalledup", "pausedup", "stoppedup", "queuedup", "checkingup"}
        if job.status != "completed" and not complete:
            continue
        if job.anime_id is None:
            continue
        anime = session.get(Anime, job.anime_id)
        if anime is None:
            continue
        source = _job_source_path(job, torrent, settings)
        if source is None:
            continue
        job.status = "importing"
        job.updated_at = utcnow_iso()
        session.flush()
        library_item = session.get(LibraryItem, job.library_item_id) if job.library_item_id else None
        transfer_mode = None
        if library_item and library_item.transfer_mode:
            transfer_mode = library_item.transfer_mode
        any_imported = False
        last_path = None
        try:
            for video in iter_video_files(source):
                result = import_video(
                    session,
                    settings,
                    source_path=video,
                    anime=anime,
                    release_title=job.release_title,
                    info_hash=job.info_hash or job.qbit_hash,
                    download_job=job,
                    transfer_mode=transfer_mode,
                )
                if result.get("status") == "imported":
                    any_imported = True
                    last_path = result.get("library_path")
                    imported += 1
                    if refresh is not None:
                        refresh.request_all(session, settings, library_path=last_path)
                    await telegram_notify.telegram_service.notify(
                        "download_imported",
                        f"Importado: {last_path}",
                    )
        except ImportError_ as exc:
            job.status = "failed"
            job.error_message = str(exc)
            job.updated_at = utcnow_iso()
            write_module_log(session, "import", str(exc), "error")
            await telegram_notify.telegram_service.notify("critical_error", f"Importación fallida: {exc}")
            continue
        if any_imported or iter_video_files(source):
            job.status = "imported"
            job.imported_at = utcnow_iso()
            job.completed_at = job.completed_at or utcnow_iso()
            job.updated_at = utcnow_iso()
            write_module_log(session, "import", f"Trabajo #{job.id} importado: {job.release_title}")
    session.flush()
    return {"imported": imported}
