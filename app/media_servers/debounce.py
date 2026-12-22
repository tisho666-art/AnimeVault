"""Cola de refresco con debounce de 20 s. No es el scheduler de watchlist."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp
from sqlalchemy.orm import Session

from app.db.models import LibraryRefreshQueue
from app.db.session import session_scope
from app.media_servers.jellyfin import JellyfinClient, JellyfinError
from app.media_servers.paths import map_library_path
from app.media_servers.plex import PlexClient, PlexError
from app.services.logs import write_module_log
from app.services.settings import SettingsService
from app.timeutil import iso_after, parse_iso, utcnow, utcnow_iso


class LibraryRefreshService:
    def __init__(self, http: aiohttp.ClientSession) -> None:
        self.http = http
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    def request(
        self,
        session: Session,
        settings: SettingsService,
        target: str,
        library_path: str | None = None,
        manual: bool = False,
    ) -> LibraryRefreshQueue:
        debounce = 0 if manual else settings.get_int("library_refresh_debounce_seconds", 20)
        now = utcnow_iso()
        pending = (
            session.query(LibraryRefreshQueue)
            .filter(
                LibraryRefreshQueue.target == target,
                LibraryRefreshQueue.status == "pending",
            )
            .one_or_none()
        )
        not_before = iso_after(debounce)
        if pending is None:
            pending = LibraryRefreshQueue(
                target=target,
                library_path=library_path,
                requested_at=now,
                not_before_at=not_before,
                status="pending",
                manual=1 if manual else 0,
            )
            session.add(pending)
        else:
            pending.requested_at = now
            pending.not_before_at = not_before
            pending.library_path = library_path or pending.library_path
            pending.manual = 1 if manual or pending.manual else 0
            pending.error_message = None
        session.flush()
        return pending

    def request_all(
        self,
        session: Session,
        settings: SettingsService,
        library_path: str | None = None,
        manual: bool = False,
    ) -> list[dict[str, Any]]:
        rows = []
        for target in ("jellyfin", "plex"):
            row = self.request(session, settings, target, library_path, manual=manual)
            rows.append({"id": row.id, "target": row.target, "not_before_at": row.not_before_at})
        return rows

    async def flush_due(self) -> int:
        session = session_scope()
        sent = 0
        try:
            settings = SettingsService(session)
            now = utcnow()
            pending = (
                session.query(LibraryRefreshQueue)
                .filter(LibraryRefreshQueue.status == "pending")
                .all()
            )
            for row in pending:
                due = parse_iso(row.not_before_at)
                if due is not None and due > now:
                    continue
                try:
                    if row.target == "jellyfin":
                        mapped = map_library_path(session, "jellyfin", row.library_path)
                        await JellyfinClient(self.http, settings).refresh(mapped)
                    elif row.target == "plex":
                        mapped = map_library_path(session, "plex", row.library_path)
                        await PlexClient(self.http, settings).refresh(mapped)
                    row.status = "sent"
                    row.error_message = None
                    sent += 1
                    write_module_log(session, row.target, f"Refresh enviado ({row.target})")
                except (JellyfinError, PlexError) as exc:
                    row.status = "failed"
                    row.error_message = str(exc)
                    write_module_log(session, row.target, str(exc), "error")
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
        return sent

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.flush_due()
            except Exception:
                pass
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=2)
            except asyncio.TimeoutError:
                continue

    def start(self) -> None:
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(self._loop(), name="library-refresh-debounce")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
