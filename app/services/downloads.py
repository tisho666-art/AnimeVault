from __future__ import annotations

from typing import Any

import aiohttp
from sqlalchemy.orm import Session

from app.db.models import DownloadJob, Release
from app.downloaders.qbittorrent import QBittorrentClient, QBittorrentError
from app.library.parser import parse_release_name
from app.scheduler.dedup import find_duplicate_job, is_duplicate_release
from app.services.logs import write_module_log
from app.services.settings import SettingsService
from app.timeutil import utcnow_iso


class DownloadService:
    def __init__(self, session: Session, http: aiohttp.ClientSession, settings: SettingsService) -> None:
        self.session = session
        self.settings = settings
        self.qbit = QBittorrentClient(http, settings)

    def _duplicate(self, info_hash: str | None, release_title: str) -> DownloadJob | None:
        if is_duplicate_release(self.session, info_hash=info_hash, release_title=release_title):
            return find_duplicate_job(self.session, info_hash=info_hash, release_title=release_title)

    async def grab(
        self,
        *,
        release_title: str,
        magnet_uri: str | None = None,
        torrent_url: str | None = None,
        info_hash: str | None = None,
        release_id: int | None = None,
        indexer_id: int | None = None,
        anime_id: int | None = None,
        library_item_id: int | None = None,
        episode_id: int | None = None,
    ) -> dict[str, Any]:
        if release_id and not (magnet_uri or torrent_url):
            release = self.session.get(Release, release_id)
            if release is None:
                raise QBittorrentError("Release no encontrada")
            magnet_uri = magnet_uri or release.magnet_uri
            torrent_url = torrent_url or release.download_url
            info_hash = info_hash or release.info_hash
            indexer_id = indexer_id or release.indexer_id
            release_title = release_title or release.title
        duplicate = self._duplicate(info_hash, release_title)
        if duplicate or is_duplicate_release(self.session, info_hash=info_hash, release_title=release_title):
            return {"status": "duplicate", "job_id": duplicate.id if duplicate else None}
        parsed = parse_release_name(release_title)
        now = utcnow_iso()
        job = DownloadJob(
            library_item_id=library_item_id,
            anime_id=anime_id,
            episode_id=episode_id,
            release_id=release_id,
            indexer_id=indexer_id,
            release_title=release_title,
            info_hash=(info_hash or "").strip().lower() or None,
            magnet_uri=magnet_uri,
            torrent_url=torrent_url,
            qbit_category=self.settings.get("qbit_category") or None,
            save_path=self.settings.get("qbit_save_path") or self.settings.get("downloads_dir"),
            status="queued",
            is_batch=1 if parsed.is_batch else 0,
            grabbed_at=now,
            updated_at=now,
        )
        self.session.add(job)
        self.session.flush()
        try:
            await self.qbit.add_torrent(
                magnet_uri=magnet_uri,
                torrent_url=None if magnet_uri else torrent_url,
                category=job.qbit_category,
                save_path=job.save_path,
            )
            job.status = "downloading"
            job.qbit_hash = (info_hash or "").strip().lower() or None
        except QBittorrentError as exc:
            job.status = "failed"
            job.error_message = str(exc)
            write_module_log(self.session, "qbittorrent", str(exc), "error")
            raise
        job.updated_at = utcnow_iso()
        self.session.flush()
        write_module_log(self.session, "qbittorrent", f"Enviado: {release_title}")
        return {"status": job.status, "job_id": job.id, "qbit_hash": job.qbit_hash}

    async def panel(self) -> list[dict[str, Any]]:
        torrents = await self.qbit.list_torrents()
        jobs = {job.qbit_hash: job for job in self.session.query(DownloadJob).all() if job.qbit_hash}
        for torrent in torrents:
            job = jobs.get(torrent.get("hash"))
            if job is None:
                continue
            job.progress = torrent.get("progress")
            job.download_speed = torrent.get("dlspeed")
            job.eta_seconds = torrent.get("eta")
            if job.status in {"imported", "importing", "removed", "failed"}:
                job.updated_at = utcnow_iso()
                continue
            state = str(torrent.get("state") or "")
            if state in {"pausedDL", "pausedUP", "stoppedDL", "stoppedUP"}:
                job.status = "paused"
            elif float(torrent.get("progress") or 0) >= 1:
                job.status = "completed"
                job.completed_at = job.completed_at or utcnow_iso()
            else:
                job.status = "downloading"
            job.updated_at = utcnow_iso()
        self.session.flush()
        return torrents
