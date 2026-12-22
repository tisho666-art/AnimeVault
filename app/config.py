"""Lee el contrato público de entorno de AnimeVault."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "on", "si", "sí"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "AnimeVault"
    data_dir: Path = Field(default=Path("/app/data"), alias="DATA_DIR")
    media_root: Path = Field(default=Path("/data"), alias="MEDIA_ROOT")
    downloads_dir: Path = Field(default=Path("/data/downloads"), alias="DOWNLOADS_DIR")
    library_dir: Path = Field(default=Path("/data/media/anime"), alias="LIBRARY_DIR")
    animevault_port: int = Field(default=8765, alias="ANIMEVAULT_PORT")
    database_url: str = Field(default="", alias="DATABASE_URL")

    qbit_host: str = Field(default="127.0.0.1", alias="QBIT_HOST")
    qbit_port: int = Field(default=8080, alias="QBIT_PORT")
    qbit_user: str = Field(default="", alias="QBIT_USER")
    qbit_pass: str = Field(default="", alias="QBIT_PASS")
    qbit_category: str = Field(default="", alias="QBIT_CATEGORY")

    flaresolverr_url: str = Field(
        default="http://127.0.0.1:8191/v1", alias="FLARESOLVERR_URL"
    )

    telegram_bot_token: str = Field(default="", alias="TELEGRAM_BOT_TOKEN")
    telegram_chat_id: str = Field(default="", alias="TELEGRAM_CHAT_ID")
    telegram_enabled: bool = Field(default=False, alias="TELEGRAM_ENABLED")
    telegram_polling_enabled: bool = Field(
        default=False, alias="TELEGRAM_POLLING_ENABLED"
    )

    jellyfin_url: str = Field(default="http://127.0.0.1:8096", alias="JELLYFIN_URL")
    jellyfin_api_key: str = Field(default="", alias="JELLYFIN_API_KEY")
    jellyfin_library_id: str = Field(default="", alias="JELLYFIN_LIBRARY_ID")

    plex_url: str = Field(default="http://127.0.0.1:32400", alias="PLEX_URL")
    plex_token: str = Field(default="", alias="PLEX_TOKEN")
    plex_library_section_id: str = Field(default="", alias="PLEX_LIBRARY_SECTION_ID")

    mal_client_id: str = Field(default="", alias="MAL_CLIENT_ID")
    tmdb_api_key: str = Field(default="", alias="TMDB_API_KEY")
    anidb_client: str = Field(default="", alias="ANIDB_CLIENT")
    anidb_clientver: str = Field(default="", alias="ANIDB_CLIENTVER")

    @field_validator(
        "telegram_enabled",
        "telegram_polling_enabled",
        mode="before",
    )
    @classmethod
    def parse_bool(cls, value: object) -> bool:
        return _as_bool(value)

    @field_validator(
        "qbit_user",
        "qbit_pass",
        "qbit_category",
        "telegram_bot_token",
        "telegram_chat_id",
        "jellyfin_api_key",
        "jellyfin_library_id",
        "plex_token",
        "plex_library_section_id",
        "database_url",
        "mal_client_id",
        "tmdb_api_key",
        "anidb_client",
        "anidb_clientver",
        mode="before",
    )
    @classmethod
    def empty_str(cls, value: object) -> str:
        if value is None:
            return ""
        return str(value)

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "animevault.db"

    @property
    def qbit_base_url(self) -> str:
        return f"http://{self.qbit_host}:{self.qbit_port}"

    def sqlalchemy_url(self) -> str:
        if self.database_url.strip():
            return self.database_url.strip()
        return f"sqlite:///{self.sqlite_path}"


@lru_cache(maxsize=1)
def get_env_settings() -> Settings:
    return Settings()


def reset_env_settings() -> None:
    get_env_settings.cache_clear()
