"""FastAPI de AnimeVault. Lifespan: scheduler de watchlist y Telegram."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api.routes import router
from app.config import get_env_settings
from app.db.session import init_db, session_scope
from app.media_servers.debounce import LibraryRefreshService
from app.notify.telegram import telegram_service
from app.scheduler.worker import WatchlistWorker
from app.services.logs import write_module_log
from app.services.settings import SettingsService
from app.web.routes import router as web_router

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("animevault")

STATIC_DIR = Path(__file__).resolve().parent / "web" / "static"


def _scheduler_disabled() -> bool:
    flag = os.environ.get("ANIMEVAULT_DISABLE_SCHEDULER", "").strip().lower()
    return flag in {"1", "true", "yes", "on"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    env = get_env_settings()
    env.data_dir.mkdir(parents=True, exist_ok=True)
    (env.data_dir / "covers").mkdir(parents=True, exist_ok=True)
    (env.data_dir / "banners").mkdir(parents=True, exist_ok=True)
    (env.data_dir / "logs").mkdir(parents=True, exist_ok=True)
    init_db(env)
    session = session_scope()
    try:
        SettingsService(session, env).seed()
        write_module_log(session, "system", "AnimeVault Fase 3 arrancado")
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

    timeout = aiohttp.ClientTimeout(total=60)
    http = aiohttp.ClientSession(timeout=timeout)
    refresh = LibraryRefreshService(http)
    app.state.http = http
    app.state.refresh = refresh
    app.state.scheduler = None
    refresh.start()
    scheduler: WatchlistWorker | None = None
    session = session_scope()
    try:
        scheduler_enabled = SettingsService(session).get_bool("scheduler_enabled")
    finally:
        session.close()
    if scheduler_enabled and not _scheduler_disabled():
        scheduler = WatchlistWorker(http, refresh)
        scheduler.start()
        app.state.scheduler = scheduler
    try:
        await telegram_service.start(http, refresh)
    except Exception as exc:
        logger.exception("No se pudo iniciar Telegram: %s", exc)
        session = session_scope()
        try:
            write_module_log(session, "telegram", f"Arranque fallido: {exc}", "error")
            session.commit()
        finally:
            session.close()
    try:
        yield
    finally:
        if scheduler is not None:
            await scheduler.stop()
        await telegram_service.stop()
        await refresh.stop()
        await http.close()


app = FastAPI(title="AnimeVault", version=__version__, lifespan=lifespan)
app.include_router(router)
app.include_router(web_router)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "app": "AnimeVault", "phase": "3"}
