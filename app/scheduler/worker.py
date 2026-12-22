"""Worker asíncrono arrancado en el lifespan de FastAPI."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from app.db.models import JobRun, ScheduledJob
from app.db.session import session_scope
from app.media_servers.debounce import LibraryRefreshService
from app.scheduler.watchlist import import_completed_jobs, scan_watchlist
from app.services.logs import write_module_log
from app.services.settings import SettingsService
from app.timeutil import iso_after, parse_iso, utcnow, utcnow_iso

logger = logging.getLogger("animevault.scheduler")

DEFAULT_INTERVALS = {
    "watchlist_scan": 900,
    "download_poll": 30,
}


class WatchlistWorker:
    def __init__(self, http: aiohttp.ClientSession, refresh: LibraryRefreshService) -> None:
        self.http = http
        self.refresh = refresh
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._lock = asyncio.Lock()

    def start(self) -> None:
        self._ensure_jobs()
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(self._loop(), name="watchlist-scheduler")
        logger.info("Scheduler de watchlist iniciado.")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    def _ensure_jobs(self) -> None:
        session = session_scope()
        try:
            settings = SettingsService(session)
            intervals = {
                "watchlist_scan": settings.get_int("watchlist_scan_interval_seconds", 900) or 900,
                "download_poll": settings.get_int("download_poll_interval_seconds", 30) or 30,
            }
            existing = {row.job_key: row for row in session.query(ScheduledJob).all()}
            now = utcnow_iso()
            for key, interval in intervals.items():
                row = existing.get(key)
                if row is None:
                    session.add(
                        ScheduledJob(
                            job_key=key,
                            enabled=1,
                            interval_seconds=interval,
                            next_run_at=now,
                        )
                    )
                else:
                    row.interval_seconds = interval
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.run_due()
            except Exception as exc:
                logger.exception("Fallo del scheduler: %s", exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=5)
            except asyncio.TimeoutError:
                continue

    async def run_due(self) -> None:
        session = session_scope()
        try:
            jobs = session.query(ScheduledJob).filter(ScheduledJob.enabled == 1).all()
            due_keys = []
            now = utcnow()
            for job in jobs:
                due = parse_iso(job.next_run_at)
                if due is None or due <= now:
                    due_keys.append(job.job_key)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
        for key in due_keys:
            await self.run_job(key)

    async def run_job(self, job_key: str, *, library_item_id: int | None = None) -> dict[str, Any]:
        async with self._lock:
            return await self._run_job(job_key, library_item_id=library_item_id)

    async def _run_job(self, job_key: str, *, library_item_id: int | None = None) -> dict[str, Any]:
        session = session_scope()
        started = utcnow_iso()
        run = JobRun(job_key=job_key, started_at=started, status="running")
        session.add(run)
        session.flush()
        result: dict[str, Any] = {}
        closed = False
        try:
            settings = SettingsService(session)
            if job_key == "watchlist_scan":
                result = await scan_watchlist(
                    session,
                    self.http,
                    settings,
                    library_item_id=library_item_id,
                )
            elif job_key == "download_poll":
                result = await import_completed_jobs(session, self.http, settings, self.refresh)
            else:
                result = {"skipped": True}
            processed = int(result.get("grabbed") or result.get("imported") or 0)
            run.status = "success"
            run.items_processed = processed
            run.finished_at = utcnow_iso()
            job = session.query(ScheduledJob).filter(ScheduledJob.job_key == job_key).one_or_none()
            interval = DEFAULT_INTERVALS.get(job_key, 60)
            if job is not None:
                interval = job.interval_seconds or interval
                job.last_run_at = utcnow_iso()
                job.last_status = "success"
                job.last_error = None
                job.next_run_at = iso_after(interval)
            write_module_log(session, "scheduler", f"Trabajo {job_key} completado", details=result)
            session.commit()
            result["status"] = "success"
            return result
        except Exception as exc:
            session.rollback()
            session.close()
            closed = True
            session = session_scope()
            try:
                run = JobRun(
                    job_key=job_key,
                    started_at=started,
                    finished_at=utcnow_iso(),
                    status="error",
                    error_message=str(exc),
                )
                session.add(run)
                job = session.query(ScheduledJob).filter(ScheduledJob.job_key == job_key).one_or_none()
                if job is not None:
                    job.last_run_at = utcnow_iso()
                    job.last_status = "error"
                    job.last_error = str(exc)
                    job.next_run_at = iso_after(job.interval_seconds or 60)
                write_module_log(session, "scheduler", f"Trabajo {job_key} falló: {exc}", "error")
                session.commit()
            finally:
                session.close()
            logger.exception("Trabajo %s falló", job_key)
            return {"status": "error", "error": str(exc)}
        finally:
            if not closed:
                session.close()
