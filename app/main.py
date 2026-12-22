"""FastAPI de AnimeVault. El scheduler de watchlist y la UI llegan en la Fase 3."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import aiohttp
from fastapi import FastAPI

from app import __version__
from app.api.routes import router
from app.config import get_env_settings
from app.db.session import init_db, session_scope
from app.media_servers.debounce import LibraryRefreshService
from app.notify.telegram import telegram_service
from app.services.logs import write_module_log
from app.services.settings import SettingsService

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("animevault")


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
        write_module_log(session, "system", "AnimeVault Fase 2 arrancado")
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
    refresh.start()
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
        await telegram_service.stop()
        await refresh.stop()
        await http.close()


app = FastAPI(title="AnimeVault", version=__version__, lifespan=lifespan)
app.include_router(router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "app": "AnimeVault", "phase": "2"}
