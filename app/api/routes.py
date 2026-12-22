"""API JSON de la Fase 2. La UI HTML queda para la Fase 3."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.models import Anime, DownloadJob, Indexer, LibraryItem, ModuleLog
from app.db.session import session_scope
from app.downloaders.qbittorrent import QBittorrentClient, QBittorrentError
from app.indexers.types import SearchQuery
from app.indexers.http import HttpClient
from app.indexers.search import search_indexers
from app.library.importer import ImportError_, import_video, iter_video_files
from app.media_servers.jellyfin import JellyfinClient, JellyfinError
from app.media_servers.plex import PlexClient, PlexError
from app.metadata.service import MetadataService
from app.notify.telegram import telegram_service
from app.indexers.credentials import IndexerConfigError
from app.services.downloads import DownloadService
from app.services.indexers import IndexerService
from app.services.settings import SettingsService
from app.services.status import collect_status, test_flaresolverr
from app.services.watchlist import WatchlistService
from app.timeutil import utcnow_iso

router = APIRouter(prefix="/api")


class SearchBody(BaseModel):
    title: str = ""
    group: str = ""
    resolution: str = ""
    audio_subs: str = ""
    sort_by: str = "seeders"
    indexer_ids: list[int] | None = None


class GrabBody(BaseModel):
    release_title: str
    magnet_uri: str | None = None
    torrent_url: str | None = None
    info_hash: str | None = None
    release_id: int | None = None
    indexer_id: int | None = None
    anime_id: int | None = None
    library_item_id: int | None = None


class ImportBody(BaseModel):
    source_path: str
    anime_id: int
    release_title: str
    info_hash: str | None = None
    download_job_id: int | None = None
    transfer_mode: str | None = None


class SettingsBody(BaseModel):
    values: dict[str, str] = Field(default_factory=dict)


class NotifyToggleBody(BaseModel):
    notify_episode_sent: bool | None = None
    notify_download_imported: bool | None = None
    notify_critical_errors: bool | None = None


class MetadataSearchBody(BaseModel):
    title: str
    provider: str | None = None


class ListImportBody(BaseModel):
    source: str
    list_status: str
    username: str


class IndexerUpdateBody(BaseModel):
    enabled: bool | None = None
    base_url: str | None = None
    api_key: str | None = None
    extra_params: str | None = None
    categories: str | None = None
    use_flaresolverr: bool | None = None
    cloudflare_fallback: bool | None = None
    priority: int | None = None
    name: str | None = None
    privacy: str | None = None
    username: str | None = None
    password: str | None = None
    passkey: str | None = None
    cookie: str | None = None
    indexer_type: str | None = None


class IndexerCreateBody(BaseModel):
    name: str
    indexer_type: str
    base_url: str
    api_key: str | None = None
    extra_params: str | None = None
    enabled: bool = True
    use_flaresolverr: bool = False
    cloudflare_fallback: bool = True
    priority: int = 50
    privacy: str = "public"
    username: str | None = None
    password: str | None = None
    passkey: str | None = None
    cookie: str | None = None
    categories: str | None = None


class WatchlistAddBody(BaseModel):
    anime_id: int
    monitored: bool = True
    preferred_resolution: str | None = None
    allowed_groups: list[str] | str | None = None
    blocked_groups: list[str] | str | None = None
    required_words: list[str] | str | None = None
    excluded_words: list[str] | str | None = None
    preferred_audio_subs: str | None = None


class WatchlistUpdateBody(BaseModel):
    monitored: bool | None = None
    preferred_resolution: str | None = None
    allowed_groups: list[str] | str | None = None
    blocked_groups: list[str] | str | None = None
    required_words: list[str] | str | None = None
    excluded_words: list[str] | str | None = None
    preferred_audio_subs: str | None = None
    library_season: int | None = None
    transfer_mode: str | None = None


def _http(request: Request):
    return request.app.state.http


def _refresh(request: Request):
    return request.app.state.refresh


@router.get("/settings")
def get_settings() -> dict[str, str]:
    session = session_scope()
    try:
        return SettingsService(session).all()
    finally:
        session.close()


@router.put("/settings")
def put_settings(body: SettingsBody) -> dict[str, str]:
    session = session_scope()
    try:
        data = SettingsService(session).update(body.values)
        session.commit()
        return data
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.get("/indexers")
def list_indexers() -> list[dict[str, Any]]:
    session = session_scope()
    try:
        rows = session.query(Indexer).order_by(Indexer.priority.asc()).all()
        return [
            {
                "id": row.id,
                "name": row.name,
                "indexer_type": row.indexer_type,
                "enabled": bool(row.enabled),
                "priority": row.priority,
                "base_url": row.base_url,
                "use_flaresolverr": bool(row.use_flaresolverr),
                "cloudflare_fallback": bool(row.cloudflare_fallback),
                "api_key": "********" if row.api_key else "",
                "privacy": row.privacy or "public",
                "username": row.username or "",
                "password": "********" if row.password else "",
                "passkey": "********" if row.passkey else "",
                "cookie": "********" if row.cookie else "",
                "extra_params": row.extra_params,
                "categories": row.categories,
                "last_success_at": row.last_success_at,
                "last_error": row.last_error,
            }
            for row in rows
        ]
    finally:
        session.close()


@router.put("/indexers/{indexer_id}")
def update_indexer(indexer_id: int, body: IndexerUpdateBody) -> dict[str, Any]:
    session = session_scope()
    try:
        row = session.get(Indexer, indexer_id)
        if row is None:
            raise HTTPException(404, "Indexer no encontrado")
        payload = body.model_dump(exclude_unset=True)
        IndexerService(session).update(indexer_id, payload)
        session.commit()
        row = session.get(Indexer, indexer_id)
        return {"id": row.id, "name": row.name, "enabled": bool(row.enabled)}
    except HTTPException:
        session.rollback()
        raise
    except IndexerConfigError as exc:
        session.rollback()
        raise HTTPException(400, str(exc)) from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.post("/indexers")
def create_indexer(body: IndexerCreateBody) -> dict[str, Any]:
    session = session_scope()
    try:
        row = IndexerService(session).create(body.model_dump())
        session.commit()
        return {"id": row.id, "name": row.name}
    except IndexerConfigError as exc:
        session.rollback()
        raise HTTPException(400, str(exc)) from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.post("/search")
async def search(body: SearchBody, request: Request) -> dict[str, Any]:
    session = session_scope()
    try:
        settings = SettingsService(session)
        http = HttpClient(_http(request), session, settings)
        payload = await search_indexers(
            session,
            http,
            SearchQuery(
                title=body.title,
                group=body.group,
                resolution=body.resolution,
                audio_subs=body.audio_subs,
                sort_by=body.sort_by or "seeders",
            ),
            indexer_ids=body.indexer_ids,
        )
        session.commit()
        return payload
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.post("/downloads")
async def grab(body: GrabBody, request: Request) -> dict[str, Any]:
    session = session_scope()
    try:
        settings = SettingsService(session)
        result = await DownloadService(session, _http(request), settings).grab(**body.model_dump())
        session.commit()
        if result.get("status") != "duplicate":
            await telegram_service.notify("episode_sent", f"Enviado a qBittorrent: {body.release_title}")
        return result
    except QBittorrentError as exc:
        session.commit()
        raise HTTPException(502, str(exc)) from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.get("/downloads")
async def downloads(request: Request) -> dict[str, Any]:
    session = session_scope()
    try:
        settings = SettingsService(session)
        torrents = await DownloadService(session, _http(request), settings).panel()
        jobs = [
            {
                "id": job.id,
                "release_title": job.release_title,
                "status": job.status,
                "progress": job.progress,
                "qbit_hash": job.qbit_hash,
            }
            for job in session.query(DownloadJob).all()
        ]
        session.commit()
        return {"torrents": torrents, "jobs": jobs}
    except QBittorrentError as exc:
        session.rollback()
        raise HTTPException(502, str(exc)) from exc
    finally:
        session.close()


@router.post("/downloads/{torrent_hash}/pause")
async def pause_download(torrent_hash: str, request: Request) -> dict[str, str]:
    return await _torrent_action(request, torrent_hash, "pause")


@router.post("/downloads/{torrent_hash}/resume")
async def resume_download(torrent_hash: str, request: Request) -> dict[str, str]:
    return await _torrent_action(request, torrent_hash, "resume")


@router.delete("/downloads/{torrent_hash}")
async def delete_download(torrent_hash: str, request: Request, delete_files: bool = False) -> dict[str, str]:
    session = session_scope()
    try:
        settings = SettingsService(session)
        await QBittorrentClient(_http(request), settings).delete(torrent_hash, delete_files=delete_files)
        job = session.query(DownloadJob).filter(DownloadJob.qbit_hash == torrent_hash).one_or_none()
        if job:
            job.status = "removed"
            job.updated_at = utcnow_iso()
        session.commit()
        return {"status": "removed"}
    except QBittorrentError as exc:
        session.rollback()
        raise HTTPException(502, str(exc)) from exc
    finally:
        session.close()


async def _torrent_action(request: Request, torrent_hash: str, action: str) -> dict[str, str]:
    session = session_scope()
    try:
        settings = SettingsService(session)
        client = QBittorrentClient(_http(request), settings)
        if action == "pause":
            await client.pause(torrent_hash)
        else:
            await client.resume(torrent_hash)
        session.commit()
        return {"status": action}
    except QBittorrentError as exc:
        session.rollback()
        raise HTTPException(502, str(exc)) from exc
    finally:
        session.close()


@router.post("/import")
async def import_release(body: ImportBody, request: Request) -> dict[str, Any]:
    session = session_scope()
    try:
        settings = SettingsService(session)
        anime = session.get(Anime, body.anime_id)
        if anime is None:
            raise HTTPException(404, "Anime no encontrado")
        job = session.get(DownloadJob, body.download_job_id) if body.download_job_id else None
        imported = []
        for video in iter_video_files(Path(body.source_path)):
            result = import_video(
                session,
                settings,
                source_path=video,
                anime=anime,
                release_title=body.release_title,
                info_hash=body.info_hash,
                download_job=job,
                transfer_mode=body.transfer_mode,
            )
            imported.append(result)
            if result.get("status") == "imported":
                _refresh(request).request_all(session, settings, library_path=result.get("library_path"))
                await telegram_service.notify(
                    "download_imported",
                    f"Importado: {result.get('library_path')}",
                )
        if job and imported:
            job.status = "imported"
            job.imported_at = utcnow_iso()
            job.updated_at = utcnow_iso()
        session.commit()
        return {"results": imported}
    except ImportError_ as exc:
        session.rollback()
        raise HTTPException(400, str(exc)) from exc
    except HTTPException:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.post("/library/scan")
async def scan_library(request: Request) -> dict[str, Any]:
    session = session_scope()
    try:
        settings = SettingsService(session)
        queued = _refresh(request).request_all(session, settings, manual=True)
        session.commit()
        await _refresh(request).flush_due()
        return {"queued": queued}
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.get("/watchlist")
def watchlist() -> list[dict[str, Any]]:
    session = session_scope()
    try:
        return WatchlistService(session).list_items(include_logs=True)
    finally:
        session.close()


@router.post("/watchlist")
def add_watchlist(body: WatchlistAddBody) -> dict[str, Any]:
    session = session_scope()
    try:
        item = WatchlistService(session).add(body.anime_id, **body.model_dump(exclude={"anime_id"}))
        session.commit()
        return WatchlistService(session).serialize(item, include_logs=True)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(404, str(exc)) from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.put("/watchlist/{item_id}")
def update_watchlist(item_id: int, body: WatchlistUpdateBody) -> dict[str, Any]:
    session = session_scope()
    try:
        item = WatchlistService(session).update(item_id, body.model_dump(exclude_unset=True))
        session.commit()
        return WatchlistService(session).serialize(item, include_logs=True)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(404, str(exc)) from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.delete("/watchlist/{item_id}")
def delete_watchlist(item_id: int) -> dict[str, str]:
    session = session_scope()
    try:
        WatchlistService(session).delete(item_id)
        session.commit()
        return {"status": "removed"}
    except ValueError as exc:
        session.rollback()
        raise HTTPException(404, str(exc)) from exc
    finally:
        session.close()


@router.post("/watchlist/scan")
async def scan_watchlist_now(request: Request) -> dict[str, Any]:
    worker = getattr(request.app.state, "scheduler", None)
    if worker is None:
        raise HTTPException(503, "Scheduler no disponible")
    return await worker.run_job("watchlist_scan")


@router.post("/watchlist/{item_id}/scan")
async def scan_watchlist_item(item_id: int, request: Request) -> dict[str, Any]:
    worker = getattr(request.app.state, "scheduler", None)
    if worker is None:
        raise HTTPException(503, "Scheduler no disponible")
    return await worker.run_job("watchlist_scan", library_item_id=item_id)


@router.post("/metadata/search")
async def metadata_search(body: MetadataSearchBody, request: Request) -> list[dict[str, Any]]:
    session = session_scope()
    try:
        settings = SettingsService(session)
        results = await MetadataService(session, _http(request), settings).search(body.title, body.provider)
        session.commit()
        return results
    except Exception as exc:
        session.rollback()
        raise HTTPException(502, str(exc)) from exc
    finally:
        session.close()


@router.post("/metadata/import-list")
async def metadata_import_list(body: ListImportBody, request: Request) -> dict[str, Any]:
    session = session_scope()
    try:
        settings = SettingsService(session)
        result = await MetadataService(session, _http(request), settings).import_list(
            body.source, body.list_status, body.username
        )
        session.commit()
        return result
    except Exception as exc:
        session.rollback()
        raise HTTPException(502, str(exc)) from exc
    finally:
        session.close()


@router.get("/status")
async def status(request: Request) -> dict[str, Any]:
    session = session_scope()
    try:
        settings = SettingsService(session)
        payload = await collect_status(session, _http(request), settings)
        session.commit()
        return payload
    finally:
        session.close()


@router.post("/tests/qbittorrent")
async def test_qbit(request: Request) -> dict[str, Any]:
    session = session_scope()
    try:
        return await QBittorrentClient(_http(request), SettingsService(session)).test_connection()
    except QBittorrentError as exc:
        raise HTTPException(502, str(exc)) from exc
    finally:
        session.close()


@router.post("/tests/jellyfin")
async def test_jellyfin(request: Request) -> dict[str, Any]:
    session = session_scope()
    try:
        return await JellyfinClient(_http(request), SettingsService(session)).test_connection()
    except JellyfinError as exc:
        raise HTTPException(502, str(exc)) from exc
    finally:
        session.close()


@router.post("/tests/plex")
async def test_plex(request: Request) -> dict[str, Any]:
    session = session_scope()
    try:
        return await PlexClient(_http(request), SettingsService(session)).test_connection()
    except PlexError as exc:
        raise HTTPException(502, str(exc)) from exc
    finally:
        session.close()


@router.post("/tests/flaresolverr")
async def test_flare(request: Request) -> dict[str, Any]:
    session = session_scope()
    try:
        return await test_flaresolverr(_http(request), SettingsService(session))
    finally:
        session.close()


@router.post("/tests/telegram")
async def test_telegram() -> dict[str, Any]:
    result = await telegram_service.send_test_message()
    if not result.get("ok"):
        raise HTTPException(400, result.get("error") or "Telegram no disponible")
    return result


@router.get("/telegram/notifications")
def get_notify() -> dict[str, bool]:
    from app.db.models import TelegramNotificationSettings

    session = session_scope()
    try:
        row = session.get(TelegramNotificationSettings, 1)
        if row is None:
            return {
                "notify_episode_sent": True,
                "notify_download_imported": True,
                "notify_critical_errors": True,
            }
        return {
            "notify_episode_sent": bool(row.notify_episode_sent),
            "notify_download_imported": bool(row.notify_download_imported),
            "notify_critical_errors": bool(row.notify_critical_errors),
        }
    finally:
        session.close()


@router.put("/telegram/notifications")
def put_notify(body: NotifyToggleBody) -> dict[str, bool]:
    from app.db.models import TelegramNotificationSettings

    session = session_scope()
    try:
        row = session.get(TelegramNotificationSettings, 1)
        if row is None:
            raise HTTPException(500, "Falta la fila de notificaciones")
        if body.notify_episode_sent is not None:
            row.notify_episode_sent = 1 if body.notify_episode_sent else 0
        if body.notify_download_imported is not None:
            row.notify_download_imported = 1 if body.notify_download_imported else 0
        if body.notify_critical_errors is not None:
            row.notify_critical_errors = 1 if body.notify_critical_errors else 0
        row.updated_at = utcnow_iso()
        session.commit()
        return {
            "notify_episode_sent": bool(row.notify_episode_sent),
            "notify_download_imported": bool(row.notify_download_imported),
            "notify_critical_errors": bool(row.notify_critical_errors),
        }
    finally:
        session.close()


@router.get("/logs")
def logs(module: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    session = session_scope()
    try:
        query = session.query(ModuleLog).order_by(ModuleLog.id.desc())
        if module:
            query = query.filter(ModuleLog.module == module)
        rows = query.limit(min(limit, 500)).all()
        return [
            {
                "id": row.id,
                "module": row.module,
                "level": row.level,
                "message": row.message,
                "details_json": row.details_json,
                "created_at": row.created_at,
            }
            for row in rows
        ]
    finally:
        session.close()
