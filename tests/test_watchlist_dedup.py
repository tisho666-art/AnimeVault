from app.config import get_env_settings, reset_env_settings
from app.db.models import Anime, DownloadJob, MediaFile
from app.db.session import init_db, session_scope
from app.scheduler.dedup import duplicate_reason, is_duplicate_release
from app.services.settings import SettingsService
from app.timeutil import utcnow_iso


def _session():
    reset_env_settings()
    init_db(get_env_settings())
    session = session_scope()
    SettingsService(session).seed()
    session.commit()
    return session


def test_dedup_by_hash_and_release_name():
    session = _session()
    try:
        now = utcnow_iso()
        session.add(
            DownloadJob(
                release_title="[SubsPlease] Frieren - 01 (1080p)",
                info_hash="abc123",
                status="downloading",
                grabbed_at=now,
                updated_at=now,
            )
        )
        session.commit()
        assert is_duplicate_release(
            session,
            info_hash="abc123",
            release_title="[SubsPlease] Frieren - 01 (1080p)",
        )
        assert is_duplicate_release(
            session,
            info_hash="ABC123",
            release_title="otro nombre",
        )
        assert is_duplicate_release(
            session,
            info_hash="ffff",
            release_title="[SubsPlease] Frieren - 01 (1080p)",
        )
        assert not is_duplicate_release(
            session,
            info_hash="ffff",
            release_title="[SubsPlease] Frieren - 02 (1080p)",
        )
        reason = duplicate_reason(
            session,
            info_hash="abc123",
            release_title="[SubsPlease] Frieren - 01 (1080p)",
        )
        assert reason is not None
        assert "hash" in reason
    finally:
        session.close()


def test_dedup_against_imported_media_files():
    session = _session()
    try:
        now = utcnow_iso()
        anime = Anime(title_official="Frieren", metadata_source="anilist", created_at=now, updated_at=now)
        session.add(anime)
        session.flush()
        session.add(
            MediaFile(
                anime_id=anime.id,
                info_hash="deadbeef",
                release_title="[Erai-raws] Frieren - 04 (1080p) :: episode.mkv",
                source_path="/data/downloads/episode.mkv",
                library_path="/data/media/anime/Frieren/Season 01/Frieren - S01E04 [1080p].mkv",
                transfer_mode="hardlink",
                imported_at=now,
            )
        )
        session.commit()
        assert is_duplicate_release(
            session,
            info_hash="deadbeef",
            release_title="cualquier",
        )
        assert is_duplicate_release(
            session,
            info_hash=None,
            release_title="[Erai-raws] Frieren - 04 (1080p)",
        )
        assert not is_duplicate_release(
            session,
            info_hash="00",
            release_title="[Erai-raws] Frieren - 05 (1080p)",
        )
    finally:
        session.close()


def test_failed_jobs_do_not_block_retry():
    session = _session()
    try:
        now = utcnow_iso()
        session.add(
            DownloadJob(
                release_title="[Group] Show - 08 (1080p)",
                info_hash="retryhash",
                status="failed",
                grabbed_at=now,
                updated_at=now,
            )
        )
        session.commit()
        assert not is_duplicate_release(
            session,
            info_hash="retryhash",
            release_title="[Group] Show - 08 (1080p)",
        )
    finally:
        session.close()
