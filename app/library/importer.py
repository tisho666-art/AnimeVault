"""Importa vídeos y subtítulos a la biblioteca, sin sobrescribir."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from app.db.models import Anime, DownloadJob, Episode, MediaFile, MediaSubtitle
from app.library.parser import parse_release_name
from app.library.renamer import destination_path
from app.library.subtitles import find_sidecar_subtitles, subtitle_destination
from app.library.transfer import TransferError, transfer_file
from app.services.logs import write_module_log
from app.services.settings import SettingsService
from app.timeutil import utcnow_iso

VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".webm"}


class ImportError_(Exception):
    pass


def _already_imported(session: Session, library_path: str, info_hash: str | None, release_title: str) -> bool:
    if session.query(MediaFile).filter(MediaFile.library_path == library_path).one_or_none():
        return True
    if info_hash:
        existing = (
            session.query(MediaFile)
            .filter(MediaFile.info_hash == info_hash, MediaFile.release_title == release_title)
            .one_or_none()
        )
        if existing:
            return True
    return False


def import_video(
    session: Session,
    settings: SettingsService,
    *,
    source_path: Path,
    anime: Anime,
    release_title: str,
    info_hash: str | None = None,
    download_job: DownloadJob | None = None,
    transfer_mode: str | None = None,
) -> dict:
    source_path = Path(source_path)
    parsed = parse_release_name(source_path.name if source_path.suffix else release_title)
    if source_path.suffix.lower() not in VIDEO_EXTS:
        parsed = parse_release_name(release_title)
    library_dir = Path(settings.get("library_dir"))
    template = settings.get("rename_template")
    mode = transfer_mode or settings.get("transfer_mode") or "hardlink"
    dest = destination_path(
        library_dir,
        official_title=anime.title_official,
        year=anime.season_year,
        parsed=parsed,
        source_path=source_path,
        template=template,
        folder_id_suffix=settings.get("folder_id_suffix"),
        tvdb_id=anime.tvdb_id,
        tmdb_id=anime.tmdb_id,
    )
    # Un lote comparte hash y nombre de release; cada episodio tiene su propia ruta.
    file_release_key = f"{release_title} :: {source_path.name}"
    if dest.exists() or _already_imported(session, str(dest), info_hash, file_release_key):
        write_module_log(session, "import", f"Duplicado omitido: {dest}", "warning")
        return {"status": "duplicate", "library_path": str(dest)}

    episode_row = None
    if parsed.episode is not None:
        episode_row = (
            session.query(Episode)
            .filter(
                Episode.anime_id == anime.id,
                Episode.episode_number == parsed.episode,
                Episode.is_special == (1 if parsed.is_special else 0),
            )
            .one_or_none()
        )

    try:
        applied = transfer_file(source_path, dest, mode)
    except TransferError as exc:
        write_module_log(session, "import", str(exc), "error")
        raise ImportError_(str(exc)) from exc

    now = utcnow_iso()
    media = MediaFile(
        anime_id=anime.id,
        episode_id=episode_row.id if episode_row else None,
        download_job_id=download_job.id if download_job else None,
        info_hash=info_hash,
        release_title=file_release_key,
        source_path=str(source_path),
        library_path=str(dest),
        transfer_mode=applied,
        resolution=parsed.resolution,
        size_bytes=dest.stat().st_size if dest.exists() else None,
        imported_at=now,
    )
    session.add(media)
    session.flush()

    imported_subs: list[str] = []
    for match in find_sidecar_subtitles(source_path):
        sub_dest = subtitle_destination(dest, match)
        if sub_dest.exists() or session.query(MediaSubtitle).filter(MediaSubtitle.library_path == str(sub_dest)).one_or_none():
            continue
        try:
            transfer_file(match.path, sub_dest, mode)
        except TransferError:
            continue
        session.add(
            MediaSubtitle(
                media_file_id=media.id,
                source_path=str(match.path),
                library_path=str(sub_dest),
                format=match.format,
                language_suffix=match.language_suffix,
                imported_at=now,
            )
        )
        imported_subs.append(str(sub_dest))
    session.flush()
    write_module_log(
        session,
        "import",
        f"Importado {dest}",
        details={"subtitles": imported_subs, "mode": applied},
    )
    return {
        "status": "imported",
        "library_path": str(dest),
        "subtitles": imported_subs,
        "transfer_mode": applied,
        "media_file_id": media.id,
    }


def iter_video_files(root: Path) -> list[Path]:
    root = Path(root)
    if root.is_file() and root.suffix.lower() in VIDEO_EXTS:
        return [root]
    files: list[Path] = []
    if root.is_dir():
        for path in root.rglob("*"):
            if path.is_file() and path.suffix.lower() in VIDEO_EXTS:
                files.append(path)
    files.sort()
    return files
