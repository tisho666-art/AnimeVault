"""Vistas HTML + HTMX: Buscador, Descargas, Watchlist, Configuración y Logs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import get_env_settings
from app.db.models import Anime, DownloadJob, LibraryItem, ModuleLog, TelegramNotificationSettings
from app.db.session import session_scope
from app.downloaders.qbittorrent import QBittorrentClient, QBittorrentError
from app.indexers.http import HttpClient
from app.indexers.search import search_indexers
from app.indexers.types import SearchQuery
from app.media_servers.jellyfin import JellyfinClient, JellyfinError
from app.media_servers.plex import PlexClient, PlexError
from app.indexers.credentials import IndexerConfigError
from app.indexers.secrets import friendly_network_error
from app.metadata.service import MetadataService, provider_notice
from app.notify.telegram import telegram_service
from app.scheduler.watchlist import scan_watchlist
from app.services.downloads import DownloadService
from app.services.indexers import IndexerService
from app.services.settings import SECRET_KEYS, SettingsService
from app.services.status import test_flaresolverr
from app.services.watchlist import WatchlistService, rules_from_form
from app.timeutil import utcnow_iso

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
router = APIRouter()

STATUS_JOB = {
    "queued": "En cola",
    "downloading": "Descargando",
    "paused": "Pausado",
    "completed": "Completado",
    "importing": "Importando",
    "imported": "Importado",
    "failed": "Error",
    "removed": "Eliminado",
}

MODULES = [
    "indexer",
    "flaresolverr",
    "qbittorrent",
    "import",
    "jellyfin",
    "plex",
    "metadata",
    "telegram",
    "scheduler",
    "system",
]


def _friendly_error(exc: Exception | str) -> str:
    text = str(exc)
    mapped = friendly_network_error(text)
    if mapped != text:
        return mapped
    lowered = text.lower()
    if "anilist http 404" in lowered or "user not found" in lowered:
        return "Usuario o lista no encontrada en AniList."
    if "mal http 404" in lowered:
        return "Usuario o lista no encontrada en MAL."
    if "anilist http" in lowered:
        return "AniList no respondió correctamente."
    if "mal http" in lowered:
        return "MAL no respondió correctamente."
    return text


def _http(request: Request):
    return request.app.state.http


def _refresh(request: Request):
    return request.app.state.refresh


def _fmt_bytes(value: Any) -> str:
    try:
        size = float(value or 0)
    except (TypeError, ValueError):
        return "—"
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    while size >= 1024 and idx < len(units) - 1:
        size /= 1024
        idx += 1
    return f"{size:.1f} {units[idx]}"


def _fmt_eta(value: Any) -> str:
    try:
        seconds = int(value or 0)
    except (TypeError, ValueError):
        return "—"
    if seconds <= 0 or seconds >= 8640000:
        return "—"
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


templates.env.filters["bytes"] = _fmt_bytes
templates.env.filters["eta"] = _fmt_eta
templates.env.filters["friendly"] = _friendly_error
templates.env.globals["job_status"] = STATUS_JOB


def _render(request: Request, name: str, context: dict[str, Any] | None = None, **kwargs: Any) -> HTMLResponse:
    payload = {"request": request, **(context or {}), **kwargs}
    return templates.TemplateResponse(request, name, payload)


def _page(request: Request, name: str, **context: Any) -> HTMLResponse:
    payload = {"nav": context.pop("nav", ""), **context}
    return _render(request, name, payload)


def _settings_for_form(session: Session) -> dict[str, str]:
    data = SettingsService(session).all(redact=True)
    return data


@router.get("/", response_class=HTMLResponse)
def home() -> RedirectResponse:
    return RedirectResponse("/buscar", status_code=302)


@router.get("/buscar", response_class=HTMLResponse)
def buscador(request: Request) -> HTMLResponse:
    session = session_scope()
    try:
        settings = SettingsService(session)
        return _page(
            request,
            "buscador.html",
            nav="buscar",
            provider=settings.get("metadata_provider") or "anilist",
            provider_notice=provider_notice(settings),
            preferred_audio=settings.get("preferred_audio_subs") or "LAT",
        )
    finally:
        session.close()


@router.get("/ui/sugerencias", response_class=HTMLResponse)
async def sugerencias(request: Request, title: str = "", provider: str = "") -> HTMLResponse:
    title = title.strip()
    if len(title) < 2:
        return HTMLResponse("")
    session = session_scope()
    try:
        settings = SettingsService(session)
        service = MetadataService(session, _http(request), settings)
        results = await service.search(title, provider or None)
        session.commit()
        return _render(
            request,
            "partials/sugerencias.html",
            {"request": request, "results": results[:8], "notice": service.last_notice},
        )
    except Exception as exc:
        session.rollback()
        return _render(
            request,
            "partials/sugerencias.html",
            {"request": request, "results": [], "error": _friendly_error(exc)},
        )
    finally:
        session.close()


@router.post("/ui/metadata", response_class=HTMLResponse)
async def metadata_lookup(
    request: Request,
    title: str = Form(""),
    provider: str = Form("anilist"),
) -> HTMLResponse:
    title = title.strip()
    if not title:
        return _render(
            request,
            "partials/metadata.html",
            {"results": [], "query": title, "error": "Escribe un título para buscar la ficha."},
        )
    session = session_scope()
    try:
        settings = SettingsService(session)
        service = MetadataService(session, _http(request), settings)
        results = await service.search(title, provider)
        session.commit()
        return _render(
            request,
            "partials/metadata.html",
            {"request": request, "results": results, "query": title, "notice": service.last_notice},
        )
    except Exception as exc:
        session.rollback()
        return _render(
            request,
            "partials/metadata.html",
            {"request": request, "results": [], "query": title, "error": _friendly_error(exc)},
        )
    finally:
        session.close()


@router.post("/ui/buscar", response_class=HTMLResponse)
async def buscar_releases(
    request: Request,
    title: str = Form(""),
    group: str = Form(""),
    resolution: str = Form(""),
    audio_subs: str = Form(""),
    sort_by: str = Form("seeders"),
) -> HTMLResponse:
    if not title.strip():
        return _render(
            request,
            "partials/resultados.html",
            {"payload": {"results": [], "errors": [], "notice": "Escribe un título para buscar torrents."}},
        )
    session = session_scope()
    try:
        settings = SettingsService(session)
        http = HttpClient(_http(request), session, settings)
        payload = await search_indexers(
            session,
            http,
            SearchQuery(
                title=title,
                group=group,
                resolution=resolution,
                audio_subs=audio_subs,
                sort_by=sort_by or "seeders",
            ),
        )
        session.commit()
        return _render(
            request,
            "partials/resultados.html",
            {"request": request, "payload": payload},
        )
    except Exception as exc:
        session.rollback()
        return _render(
            request,
            "partials/resultados.html",
            {"request": request, "payload": {"results": [], "errors": [{"indexer": "búsqueda", "error": _friendly_error(exc)}]}},
        )
    finally:
        session.close()


@router.post("/ui/descargar", response_class=HTMLResponse)
async def descargar_release(
    request: Request,
    release_title: str = Form(...),
    magnet_uri: str = Form(""),
    torrent_url: str = Form(""),
    info_hash: str = Form(""),
    indexer_id: str = Form(""),
    anime_id: str = Form(""),
) -> HTMLResponse:
    session = session_scope()
    try:
        settings = SettingsService(session)
        result = await DownloadService(session, _http(request), settings).grab(
            release_title=release_title,
            magnet_uri=magnet_uri or None,
            torrent_url=torrent_url or None,
            info_hash=info_hash or None,
            indexer_id=int(indexer_id) if indexer_id else None,
            anime_id=int(anime_id) if anime_id else None,
        )
        session.commit()
        if result.get("status") != "duplicate":
            await telegram_service.notify("episode_sent", f"Enviado a qBittorrent: {release_title}")
        message = "Ya estaba en la cola o importado." if result.get("status") == "duplicate" else "Enviado a qBittorrent."
        return HTMLResponse(f'<span class="text-emerald-400 text-sm">{message}</span>')
    except QBittorrentError as exc:
        session.commit()
        return HTMLResponse(f'<span class="text-rose-400 text-sm">{_friendly_error(exc)}</span>')
    except Exception as exc:
        session.rollback()
        return HTMLResponse(f'<span class="text-rose-400 text-sm">{_friendly_error(exc)}</span>')
    finally:
        session.close()


@router.post("/ui/watchlist/add", response_class=HTMLResponse)
async def ui_add_watchlist(request: Request, anime_id: int = Form(...)) -> HTMLResponse:
    session = session_scope()
    try:
        preferred = SettingsService(session).get("preferred_audio_subs") or "LAT"
        item = WatchlistService(session).add(anime_id, preferred_audio_subs=preferred)
        anime = session.get(Anime, anime_id)
        if anime is not None:
            await MetadataService(session, _http(request), SettingsService(session)).cache_images(anime)
        session.commit()
        return HTMLResponse(
            f'<span class="text-emerald-400 text-sm">Añadido a la watchlist (#{item.id}).</span>'
        )
    except ValueError as exc:
        session.rollback()
        return HTMLResponse(f'<span class="text-rose-400 text-sm">{exc}</span>')
    finally:
        session.close()


@router.get("/descargas", response_class=HTMLResponse)
def descargas(request: Request) -> HTMLResponse:
    return _page(request, "descargas.html", nav="descargas")


async def _downloads_context(request: Request, session: Session) -> dict[str, Any]:
    settings = SettingsService(session)
    error = None
    torrents: list[dict[str, Any]] = []
    try:
        torrents = await DownloadService(session, _http(request), settings).panel()
    except QBittorrentError as exc:
        error = _friendly_error(exc)
    jobs = session.query(DownloadJob).order_by(DownloadJob.id.desc()).all()
    jobs_by_hash = {job.qbit_hash: job for job in jobs if job.qbit_hash}
    rows = []
    for torrent in torrents:
        job = jobs_by_hash.get(torrent.get("hash"))
        rows.append({"torrent": torrent, "job": job})
    orphan_jobs = [job for job in jobs if not job.qbit_hash or job.qbit_hash not in {t.get("hash") for t in torrents}]
    session.flush()
    return {"rows": rows, "jobs": jobs, "orphan_jobs": orphan_jobs, "error": error}


@router.get("/ui/descargas", response_class=HTMLResponse)
async def ui_descargas(request: Request) -> HTMLResponse:
    session = session_scope()
    try:
        context = await _downloads_context(request, session)
        session.commit()
        return _render(request, "partials/descargas.html", context)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.post("/ui/descargas/{torrent_hash}/{action}", response_class=HTMLResponse)
async def ui_download_action(torrent_hash: str, action: str, request: Request) -> HTMLResponse:
    session = session_scope()
    try:
        client = QBittorrentClient(_http(request), SettingsService(session))
        if action == "pause":
            await client.pause(torrent_hash)
        elif action == "resume":
            await client.resume(torrent_hash)
        elif action == "delete":
            await client.delete(torrent_hash, delete_files=False)
            job = session.query(DownloadJob).filter(DownloadJob.qbit_hash == torrent_hash).one_or_none()
            if job:
                job.status = "removed"
                job.updated_at = utcnow_iso()
        else:
            raise HTTPException(400, "Acción no válida")
        context = await _downloads_context(request, session)
        session.commit()
        return _render(request, "partials/descargas.html", context)
    except QBittorrentError as exc:
        session.rollback()
        return HTMLResponse(f'<p class="text-rose-400">{exc}</p>')
    finally:
        session.close()


async def _cache_watchlist_covers(request: Request, session: Session) -> None:
    service = MetadataService(session, _http(request), SettingsService(session))
    for item in session.query(LibraryItem).all():
        anime = session.get(Anime, item.anime_id)
        if anime is None or not anime.cover_url:
            continue
        cached = Path(anime.cover_cache_path) if anime.cover_cache_path else None
        if cached is not None and cached.is_file():
            continue
        await service.cache_images(anime)


@router.get("/watchlist", response_class=HTMLResponse)
async def watchlist_page(request: Request) -> HTMLResponse:
    session = session_scope()
    try:
        await _cache_watchlist_covers(request, session)
        session.commit()
        items = WatchlistService(session).list_items(include_logs=True)
        settings = SettingsService(session)
        return _page(
            request,
            "watchlist.html",
            nav="watchlist",
            items=items,
            anilist_username=settings.get("anilist_username"),
            mal_username=settings.get("mal_username"),
            metadata_provider=settings.get("metadata_provider") or "anilist",
            provider_notice=provider_notice(settings),
        )
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.get("/ui/watchlist", response_class=HTMLResponse)
def ui_watchlist(request: Request) -> HTMLResponse:
    session = session_scope()
    try:
        items = WatchlistService(session).list_items(include_logs=True)
        return _render(
            request,
            "partials/watchlist.html",
            {"request": request, "items": items},
        )
    finally:
        session.close()


@router.post("/ui/watchlist/scan", response_class=HTMLResponse)
async def ui_scan_all(request: Request) -> HTMLResponse:
    session = session_scope()
    try:
        settings = SettingsService(session)
        result = await scan_watchlist(session, _http(request), settings)
        session.commit()
        items = WatchlistService(session).list_items(include_logs=True)
        notice = f"Escaneo: {result.get('series', 0)} series, {result.get('grabbed', 0)} enviados."
        return _render(
            request,
            "partials/watchlist.html",
            {"request": request, "items": items, "notice": notice},
        )
    except Exception as exc:
        session.rollback()
        return HTMLResponse(f'<p class="text-rose-400">{_friendly_error(exc)}</p>')
    finally:
        session.close()


@router.post("/ui/watchlist/import-list", response_class=HTMLResponse)
async def ui_import_list(
    request: Request,
    source: str = Form(...),
    list_status: str = Form(...),
    username: str = Form(""),
) -> HTMLResponse:
    if not username.strip():
        session = session_scope()
        try:
            items = WatchlistService(session).list_items(include_logs=True)
            return _render(
                request,
                "partials/watchlist.html",
                {"items": items, "error": "Indica el usuario de AniList o MAL."},
            )
        finally:
            session.close()
    session = session_scope()
    try:
        settings = SettingsService(session)
        result = await MetadataService(session, _http(request), settings).import_list(source, list_status, username)
        await _cache_watchlist_covers(request, session)
        session.commit()
        items = WatchlistService(session).list_items(include_logs=True)
        notice = f"Importadas {result.get('imported', 0)}, omitidas {result.get('skipped', 0)}."
        if result.get("notice"):
            notice = f"{result['notice']} {notice}"
        return _render(
            request,
            "partials/watchlist.html",
            {"request": request, "items": items, "notice": notice},
        )
    except Exception as exc:
        session.rollback()
        items = WatchlistService(session).list_items(include_logs=True)
        return _render(
            request,
            "partials/watchlist.html",
            {"items": items, "error": _friendly_error(exc)},
        )
    finally:
        session.close()


@router.post("/ui/watchlist/{item_id}", response_class=HTMLResponse)
async def ui_update_watchlist(item_id: int, request: Request) -> HTMLResponse:
    form = dict(await request.form())
    session = session_scope()
    try:
        WatchlistService(session).update(item_id, rules_from_form(form))
        session.commit()
        items = WatchlistService(session).list_items(include_logs=True)
        return _render(
            request,
            "partials/watchlist.html",
            {"request": request, "items": items, "notice": "Reglas guardadas."},
        )
    except ValueError as exc:
        session.rollback()
        return HTMLResponse(f'<p class="text-rose-400">{exc}</p>')
    finally:
        session.close()


@router.post("/ui/watchlist/{item_id}/toggle", response_class=HTMLResponse)
def ui_toggle_watchlist(item_id: int, request: Request) -> HTMLResponse:
    session = session_scope()
    try:
        service = WatchlistService(session)
        item = service.get_item(item_id)
        if item is None:
            raise ValueError("Entrada no encontrada")
        service.update(item_id, {"monitored": not bool(item.monitored)})
        session.commit()
        items = service.list_items(include_logs=True)
        return _render(request, "partials/watchlist.html", {"items": items})
    except ValueError as exc:
        session.rollback()
        return HTMLResponse(f'<p class="text-rose-400">{exc}</p>')
    finally:
        session.close()


@router.post("/ui/watchlist/{item_id}/delete", response_class=HTMLResponse)
def ui_delete_watchlist(item_id: int, request: Request) -> HTMLResponse:
    session = session_scope()
    try:
        WatchlistService(session).delete(item_id)
        session.commit()
        items = WatchlistService(session).list_items(include_logs=True)
        return _render(request, "partials/watchlist.html", {"items": items})
    except ValueError as exc:
        session.rollback()
        return HTMLResponse(f'<p class="text-rose-400">{exc}</p>')
    finally:
        session.close()


@router.post("/ui/watchlist/{item_id}/scan", response_class=HTMLResponse)
async def ui_scan_item(item_id: int, request: Request) -> HTMLResponse:
    session = session_scope()
    try:
        settings = SettingsService(session)
        result = await scan_watchlist(session, _http(request), settings, library_item_id=item_id)
        session.commit()
        items = WatchlistService(session).list_items(include_logs=True)
        notice = f"Búsqueda hecha: {result.get('grabbed', 0)} enviados, {result.get('skipped', 0)} omitidos."
        return _render(
            request,
            "partials/watchlist.html",
            {"request": request, "items": items, "notice": notice},
        )
    except Exception as exc:
        session.rollback()
        return HTMLResponse(f'<p class="text-rose-400">{_friendly_error(exc)}</p>')
    finally:
        session.close()


@router.get("/config", response_class=HTMLResponse)
def config_page(request: Request, module: str = "") -> HTMLResponse:
    session = session_scope()
    try:
        settings_service = SettingsService(session)
        settings = _settings_for_form(session)
        indexers = IndexerService(session).list_public()
        notify = session.get(TelegramNotificationSettings, 1)
        logs_query = session.query(ModuleLog).order_by(ModuleLog.id.desc())
        if module:
            logs_query = logs_query.filter(ModuleLog.module == module)
        logs = logs_query.limit(120).all()
        return _page(
            request,
            "config.html",
            nav="config",
            settings=settings,
            indexers=indexers,
            notify=notify,
            logs=logs,
            modules=MODULES,
            selected_module=module,
            provider_notice=provider_notice(settings_service),
            tmdb_configured=bool((settings_service.get("tmdb_api_key") or settings_service.env.tmdb_api_key or "").strip()),
            anidb_configured=bool((settings_service.get("anidb_client") or settings_service.env.anidb_client or "").strip()),
        )
    finally:
        session.close()


@router.post("/ui/config/settings", response_class=HTMLResponse)
async def ui_save_settings(request: Request) -> HTMLResponse:
    form = await request.form()
    values: dict[str, str] = {}
    for key, value in form.items():
        if key in {"csrf"}:
            continue
        text = str(value)
        if key in SECRET_KEYS and text in {"", "********"}:
            continue
        values[key] = text
    session = session_scope()
    try:
        SettingsService(session).update(values)
        session.commit()
        return HTMLResponse('<p class="text-emerald-400 text-sm">Ajustes guardados.</p>')
    except Exception as exc:
        session.rollback()
        return HTMLResponse(f'<p class="text-rose-400 text-sm">{exc}</p>')
    finally:
        session.close()


def _indexer_form(form: Any) -> dict[str, Any]:
    return {
        "name": form.get("name"),
        "indexer_type": form.get("indexer_type"),
        "base_url": form.get("base_url"),
        "priority": form.get("priority"),
        "privacy": form.get("privacy") or "public",
        "enabled": bool(form.get("enabled")),
        "use_flaresolverr": bool(form.get("use_flaresolverr")),
        "cloudflare_fallback": bool(form.get("cloudflare_fallback")),
        "api_key": form.get("api_key"),
        "username": form.get("username"),
        "password": form.get("password"),
        "passkey": form.get("passkey"),
        "cookie": form.get("cookie"),
        "extra_params": form.get("extra_params"),
        "categories": form.get("categories"),
    }


@router.post("/ui/config/indexers/{indexer_id}", response_class=HTMLResponse)
async def ui_save_indexer(indexer_id: int, request: Request) -> HTMLResponse:
    form = await request.form()
    session = session_scope()
    try:
        IndexerService(session).update(indexer_id, _indexer_form(form))
        session.commit()
        return HTMLResponse('<p class="text-emerald-400 text-sm">Indexer actualizado.</p>')
    except IndexerConfigError as exc:
        session.rollback()
        return HTMLResponse(f'<p class="text-rose-400 text-sm">{exc}</p>')
    except Exception as exc:
        session.rollback()
        return HTMLResponse(f'<p class="text-rose-400 text-sm">{exc}</p>')
    finally:
        session.close()


@router.post("/ui/config/indexers", response_class=HTMLResponse)
async def ui_create_indexer(request: Request) -> HTMLResponse:
    form = await request.form()
    session = session_scope()
    try:
        values = _indexer_form(form)
        values["enabled"] = True
        IndexerService(session).create(values)
        session.commit()
        response = HTMLResponse('<p class="text-emerald-400 text-sm">Indexer creado.</p>')
        response.headers["HX-Refresh"] = "true"
        return response
    except IndexerConfigError as exc:
        session.rollback()
        return HTMLResponse(f'<p class="text-rose-400 text-sm">{exc}</p>')
    except Exception as exc:
        session.rollback()
        return HTMLResponse(f'<p class="text-rose-400 text-sm">{exc}</p>')
    finally:
        session.close()


@router.post("/ui/config/indexers/{indexer_id}/delete", response_class=HTMLResponse)
def ui_delete_indexer(indexer_id: int) -> HTMLResponse:
    session = session_scope()
    try:
        IndexerService(session).delete(indexer_id)
        session.commit()
        response = HTMLResponse('<p class="text-emerald-400 text-sm">Indexer eliminado.</p>')
        response.headers["HX-Refresh"] = "true"
        return response
    except IndexerConfigError as exc:
        session.rollback()
        return HTMLResponse(f'<p class="text-rose-400 text-sm">{exc}</p>')
    finally:
        session.close()


@router.post("/ui/config/indexers/{indexer_id}/test", response_class=HTMLResponse)
async def ui_test_indexer(indexer_id: int, request: Request) -> HTMLResponse:
    session = session_scope()
    try:
        settings = SettingsService(session)
        http = HttpClient(_http(request), session, settings)
        result = await IndexerService(session).test_connection(indexer_id, http)
        session.commit()
        if result.get("ok"):
            return HTMLResponse('<span class="text-emerald-400 text-sm">Conexión correcta.</span>')
        return HTMLResponse(
            f'<span class="text-rose-400 text-sm">{_friendly_error(result.get("error") or "Error")}</span>'
        )
    except IndexerConfigError as exc:
        session.rollback()
        return HTMLResponse(f'<span class="text-rose-400 text-sm">{exc}</span>')
    except Exception as exc:
        session.rollback()
        return HTMLResponse(f'<span class="text-rose-400 text-sm">{_friendly_error(exc)}</span>')
    finally:
        session.close()


@router.post("/ui/config/telegram", response_class=HTMLResponse)
async def ui_save_telegram(request: Request) -> HTMLResponse:
    form = await request.form()
    session = session_scope()
    try:
        row = session.get(TelegramNotificationSettings, 1)
        if row is None:
            raise HTTPException(500, "Falta la fila de notificaciones")
        row.notify_episode_sent = 1 if form.get("notify_episode_sent") else 0
        row.notify_download_imported = 1 if form.get("notify_download_imported") else 0
        row.notify_critical_errors = 1 if form.get("notify_critical_errors") else 0
        row.updated_at = utcnow_iso()
        session.commit()
        return HTMLResponse('<p class="text-emerald-400 text-sm">Avisos de Telegram guardados.</p>')
    finally:
        session.close()


@router.post("/ui/tests/{kind}", response_class=HTMLResponse)
async def ui_test(kind: str, request: Request) -> HTMLResponse:
    session = session_scope()
    try:
        settings = SettingsService(session)
        if kind == "qbittorrent":
            result = await QBittorrentClient(_http(request), settings).test_connection()
        elif kind == "jellyfin":
            result = await JellyfinClient(_http(request), settings).test_connection()
        elif kind == "plex":
            result = await PlexClient(_http(request), settings).test_connection()
        elif kind == "flaresolverr":
            result = await test_flaresolverr(_http(request), settings)
        elif kind == "telegram":
            result = await telegram_service.send_test_message()
        elif kind == "scan":
            queued = _refresh(request).request_all(session, settings, manual=True)
            session.commit()
            await _refresh(request).flush_due()
            result = {"ok": True, "queued": queued}
        else:
            result = {"ok": False, "error": "Prueba desconocida"}
        ok = bool(result.get("ok"))
        label = "Correcto" if ok else "Error"
        color = "text-emerald-400" if ok else "text-rose-400"
        detail = result.get("version") or result.get("error") or result.get("status") or ""
        if detail:
            detail = _friendly_error(str(detail))
        if not ok and kind == "telegram" and "TOKEN" in str(result.get("error") or ""):
            detail = "Falta el token del bot de Telegram."
        return HTMLResponse(f'<span class="{color} text-sm">{label} {detail}</span>')
    except (QBittorrentError, JellyfinError, PlexError) as exc:
        return HTMLResponse(f'<span class="text-rose-400 text-sm">{_friendly_error(exc)}</span>')
    except Exception as exc:
        return HTMLResponse(f'<span class="text-rose-400 text-sm">{_friendly_error(exc)}</span>')
    finally:
        session.close()


@router.get("/ui/logs", response_class=HTMLResponse)
def ui_logs(request: Request, module: str = "") -> HTMLResponse:
    session = session_scope()
    try:
        query = session.query(ModuleLog).order_by(ModuleLog.id.desc())
        if module:
            query = query.filter(ModuleLog.module == module)
        logs = query.limit(120).all()
        return _render(
            request,
            "partials/logs.html",
            {"request": request, "logs": logs, "modules": MODULES, "selected_module": module},
        )
    finally:
        session.close()


@router.get("/covers/{anime_id}")
def cover_image(anime_id: int):
    session = session_scope()
    try:
        anime = session.get(Anime, anime_id)
        if anime and anime.cover_cache_path and Path(anime.cover_cache_path).is_file():
            return FileResponse(anime.cover_cache_path)
        if anime and anime.cover_url:
            return RedirectResponse(anime.cover_url)
        env = get_env_settings()
        fallback = env.data_dir / "covers" / f"{anime_id}.jpg"
        if fallback.is_file():
            return FileResponse(fallback)
        raise HTTPException(404, "Carátula no disponible")
    finally:
        session.close()
