"""Deduplicación por hash de torrent y nombre de release en SQLite."""

from __future__ import annotations

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.db.models import DownloadJob, MediaFile

SKIP_JOB_STATUSES = {"failed", "removed"}


def _norm_hash(info_hash: str | None) -> str | None:
    if not info_hash:
        return None
    value = info_hash.strip().lower()
    return value or None


def _norm_title(release_title: str | None) -> str:
    return (release_title or "").strip()


def find_duplicate_job(
    session: Session,
    *,
    info_hash: str | None,
    release_title: str,
) -> DownloadJob | None:
    title = _norm_title(release_title)
    torrent_hash = _norm_hash(info_hash)
    query = session.query(DownloadJob).filter(DownloadJob.status.notin_(tuple(SKIP_JOB_STATUSES)))
    clauses = []
    if torrent_hash:
        clauses.append(DownloadJob.info_hash == torrent_hash)
        clauses.append(DownloadJob.qbit_hash == torrent_hash)
    if title:
        clauses.append(DownloadJob.release_title == title)
    if not clauses:
        return None
    return query.filter(or_(*clauses)).order_by(DownloadJob.id.desc()).first()


def find_duplicate_media(
    session: Session,
    *,
    info_hash: str | None,
    release_title: str,
) -> MediaFile | None:
    title = _norm_title(release_title)
    torrent_hash = _norm_hash(info_hash)
    if torrent_hash:
        row = (
            session.query(MediaFile)
            .filter(MediaFile.info_hash == torrent_hash)
            .order_by(MediaFile.id.desc())
            .first()
        )
        if row is not None:
            return row
    if title:
        row = (
            session.query(MediaFile)
            .filter(
                or_(
                    MediaFile.release_title == title,
                    MediaFile.release_title.like(f"{title} :: %"),
                )
            )
            .order_by(MediaFile.id.desc())
            .first()
        )
        if row is not None:
            return row
    if torrent_hash and title:
        row = (
            session.query(MediaFile)
            .filter(MediaFile.info_hash == torrent_hash, MediaFile.release_title == title)
            .one_or_none()
        )
        if row is not None:
            return row
    return None


def is_duplicate_release(
    session: Session,
    *,
    info_hash: str | None,
    release_title: str,
) -> bool:
    """True si el hash o el nombre de release ya está en trabajos o importaciones."""
    if find_duplicate_job(session, info_hash=info_hash, release_title=release_title) is not None:
        return True
    return find_duplicate_media(session, info_hash=info_hash, release_title=release_title) is not None


def duplicate_reason(
    session: Session,
    *,
    info_hash: str | None,
    release_title: str,
) -> str | None:
    job = find_duplicate_job(session, info_hash=info_hash, release_title=release_title)
    if job is not None:
        torrent_hash = _norm_hash(info_hash)
        if torrent_hash and (job.info_hash == torrent_hash or job.qbit_hash == torrent_hash):
            return f"hash ya registrado en el trabajo #{job.id}"
        return f"nombre de release ya registrado en el trabajo #{job.id}"
    media = find_duplicate_media(session, info_hash=info_hash, release_title=release_title)
    if media is not None:
        torrent_hash = _norm_hash(info_hash)
        if torrent_hash and media.info_hash == torrent_hash:
            return f"hash ya importado (#{media.id})"
        return f"nombre de release ya importado (#{media.id})"
    return None
