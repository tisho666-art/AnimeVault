"""Ajustes: el entorno rellena claves nuevas; después manda la tabla settings."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.config import Settings, get_env_settings
from app.db.models import Indexer, PathMapping, ScheduledJob, Setting, TelegramNotificationSettings
from app.timeutil import utcnow_iso

DEFAULTS: dict[str, str] = {
    "app_name": "AnimeVault",
    "ui_language": "es",
    "ui_theme": "dark",
    "transfer_mode": "hardlink",
    "rename_template": "{Titulo} - S{temp:02d}E{ep:02d} [{calidad}].{ext}",
    "folder_id_suffix": "",
    "library_dir": "/data/media/anime",
    "downloads_dir": "/data/downloads",
    "qbit_host": "127.0.0.1",
    "qbit_port": "8080",
    "qbit_user": "",
    "qbit_pass": "",
    "qbit_category": "",
    "qbit_save_path": "/data/downloads",
    "flaresolverr_url": "http://127.0.0.1:8191/v1",
    "flaresolverr_timeout_seconds": "60",
    "direct_timeout_seconds": "20",
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "telegram_enabled": "false",
    "telegram_polling_enabled": "false",
    "telegram_parse_mode": "HTML",
    "jellyfin_url": "http://127.0.0.1:8096",
    "jellyfin_api_key": "",
    "jellyfin_library_id": "",
    "plex_url": "http://127.0.0.1:32400",
    "plex_token": "",
    "plex_library_section_id": "",
    "library_refresh_debounce_seconds": "20",
    "metadata_provider": "anilist",
    "mal_api_mode": "jikan",
    "mal_client_id": "",
    "tmdb_api_key": "",
    "anidb_client": "",
    "anidb_clientver": "",
    "anilist_username": "",
    "mal_username": "",
    "preferred_audio_subs": "LAT",
    "watchlist_scan_interval_seconds": "900",
    "download_poll_interval_seconds": "30",
    "scheduler_enabled": "true",
}

ENV_KEYS = {
    "library_dir": "library_dir",
    "downloads_dir": "downloads_dir",
    "qbit_host": "qbit_host",
    "qbit_port": "qbit_port",
    "qbit_user": "qbit_user",
    "qbit_pass": "qbit_pass",
    "qbit_category": "qbit_category",
    "flaresolverr_url": "flaresolverr_url",
    "telegram_bot_token": "telegram_bot_token",
    "telegram_chat_id": "telegram_chat_id",
    "telegram_enabled": "telegram_enabled",
    "telegram_polling_enabled": "telegram_polling_enabled",
    "jellyfin_url": "jellyfin_url",
    "jellyfin_api_key": "jellyfin_api_key",
    "jellyfin_library_id": "jellyfin_library_id",
    "plex_url": "plex_url",
    "plex_token": "plex_token",
    "plex_library_section_id": "plex_library_section_id",
    "mal_client_id": "mal_client_id",
    "tmdb_api_key": "tmdb_api_key",
    "anidb_client": "anidb_client",
    "anidb_clientver": "anidb_clientver",
}

SECRET_KEYS = {
    "qbit_pass",
    "telegram_bot_token",
    "jellyfin_api_key",
    "plex_token",
    "tmdb_api_key",
}


def _env_values(env: Settings) -> dict[str, str]:
    return {
        "library_dir": str(env.library_dir),
        "downloads_dir": str(env.downloads_dir),
        "qbit_host": env.qbit_host,
        "qbit_port": str(env.qbit_port),
        "qbit_user": env.qbit_user,
        "qbit_pass": env.qbit_pass,
        "qbit_category": env.qbit_category,
        "qbit_save_path": str(env.downloads_dir),
        "flaresolverr_url": env.flaresolverr_url,
        "telegram_bot_token": env.telegram_bot_token,
        "telegram_chat_id": env.telegram_chat_id,
        "telegram_enabled": "true" if env.telegram_enabled else "false",
        "telegram_polling_enabled": "true" if env.telegram_polling_enabled else "false",
        "jellyfin_url": env.jellyfin_url,
        "jellyfin_api_key": env.jellyfin_api_key,
        "jellyfin_library_id": env.jellyfin_library_id,
        "plex_url": env.plex_url,
        "plex_token": env.plex_token,
        "plex_library_section_id": env.plex_library_section_id,
        "mal_client_id": env.mal_client_id,
        "mal_api_mode": "mal_v2" if env.mal_client_id.strip() else "jikan",
        "tmdb_api_key": env.tmdb_api_key,
        "anidb_client": env.anidb_client,
        "anidb_clientver": env.anidb_clientver,
    }


class SettingsService:
    def __init__(self, session: Session, env: Settings | None = None) -> None:
        self.session = session
        self.env = env or get_env_settings()

    def seed(self) -> None:
        now = utcnow_iso()
        existing = {row.key for row in self.session.query(Setting).all()}
        values = dict(DEFAULTS)
        values.update(_env_values(self.env))
        for key, value in values.items():
            if key not in existing:
                self.session.add(Setting(key=key, value=value, updated_at=now))
        if self.session.get(TelegramNotificationSettings, 1) is None:
            self.session.add(
                TelegramNotificationSettings(
                    id=1,
                    notify_episode_sent=1,
                    notify_download_imported=1,
                    notify_critical_errors=1,
                    updated_at=now,
                )
            )
        self._seed_indexers(now)
        self._seed_path_mappings()
        self._seed_scheduled_jobs()
        self.session.flush()

    def _seed_indexers(self, now: str) -> None:
        defaults = [
            ("Nyaa.si", "nyaa", "https://nyaa.si", 1, 10),
            ("AnimeTosho", "animetosho", "https://feed.animetosho.org/json", 1, 20),
            ("RSS genérico", "rss", "", 0, 80),
            ("Torznab genérico", "torznab", "", 0, 90),
        ]
        existing = {row.name for row in self.session.query(Indexer).all()}
        for name, indexer_type, base_url, enabled, priority in defaults:
            if name in existing:
                continue
            self.session.add(
                Indexer(
                    name=name,
                    indexer_type=indexer_type,
                    enabled=enabled,
                    priority=priority,
                    base_url=base_url or "https://example.invalid/rss",
                    use_flaresolverr=0,
                    cloudflare_fallback=1,
                    privacy="public",
                    created_at=now,
                    updated_at=now,
                )
            )

    def _seed_path_mappings(self) -> None:
        wanted = [
            ("qbittorrent", "/data", "/data"),
            ("jellyfin", "/Anime2", "/data"),
            ("plex", "/Anime2", "/data"),
        ]
        existing = {(row.client, row.remote_path) for row in self.session.query(PathMapping).all()}
        for client, remote, local in wanted:
            if (client, remote) not in existing:
                self.session.add(PathMapping(client=client, remote_path=remote, local_path=local))

    def _seed_scheduled_jobs(self) -> None:
        wanted = {
            "watchlist_scan": 900,
            "download_poll": 30,
        }
        existing = {row.job_key for row in self.session.query(ScheduledJob).all()}
        now = utcnow_iso()
        for key, interval in wanted.items():
            if key in existing:
                continue
            self.session.add(
                ScheduledJob(
                    job_key=key,
                    enabled=1,
                    interval_seconds=interval,
                    next_run_at=now,
                )
            )

    def get(self, key: str, default: str = "") -> str:
        row = self.session.get(Setting, key)
        if row is None:
            return DEFAULTS.get(key, default)
        return row.value

    def get_bool(self, key: str) -> bool:
        return self.get(key).strip().lower() in {"1", "true", "yes", "on", "si", "sí"}

    def get_int(self, key: str, default: int = 0) -> int:
        try:
            return int(self.get(key, str(default)))
        except ValueError:
            return default

    def all(self, redact: bool = True) -> dict[str, str]:
        data = dict(DEFAULTS)
        for row in self.session.query(Setting).all():
            data[row.key] = row.value
        if redact:
            for key in SECRET_KEYS:
                if data.get(key):
                    data[key] = "********"
        return data

    def update(self, values: dict[str, str]) -> dict[str, str]:
        now = utcnow_iso()
        for key, value in values.items():
            if key not in DEFAULTS:
                continue
            if key in SECRET_KEYS and value == "********":
                continue
            row = self.session.get(Setting, key)
            if row is None:
                self.session.add(Setting(key=key, value=str(value), updated_at=now))
            else:
                row.value = str(value)
                row.updated_at = now
        if self.get("mal_client_id").strip():
            mode = self.session.get(Setting, "mal_api_mode")
            if mode is not None and "mal_api_mode" not in values:
                mode.value = "mal_v2"
                mode.updated_at = now
        self.session.flush()
        return self.all()

    def authorized_chat_ids(self) -> set[str]:
        raw = self.get("telegram_chat_id")
        return {part.strip() for part in raw.split(",") if part.strip()}
