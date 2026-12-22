"""Motor SQLite (o DATABASE_URL) y arranque del esquema."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_env_settings

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 1

_engine: Engine | None = None
SessionLocal: sessionmaker[Session] | None = None


def _sqlite_on_connect(dbapi_connection, _connection_record) -> None:  # type: ignore[no-untyped-def]
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute("PRAGMA journal_mode = WAL")
    cursor.execute("PRAGMA busy_timeout = 5000")
    cursor.close()


def create_db_engine(settings: Settings | None = None) -> Engine:
    settings = settings or get_env_settings()
    url = settings.sqlalchemy_url()
    kwargs: dict = {"future": True}
    if url.startswith("sqlite"):
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        event.listen(engine, "connect", _sqlite_on_connect)
    return engine


def apply_schema(engine: Engine) -> None:
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    statements = [part.strip() for part in sql.split(";") if part.strip()]
    with engine.begin() as conn:
        if engine.dialect.name == "sqlite":
            conn.exec_driver_sql("PRAGMA foreign_keys = ON")
        existing = conn.execute(
            text(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            )
        ).fetchone() if engine.dialect.name == "sqlite" else None
        if existing:
            applied = conn.execute(
                text("SELECT version FROM schema_migrations WHERE version = :v"),
                {"v": SCHEMA_VERSION},
            ).fetchone()
            if applied:
                return
        for statement in statements:
            if statement.upper().startswith("PRAGMA"):
                if engine.dialect.name == "sqlite":
                    conn.exec_driver_sql(statement)
                continue
            conn.exec_driver_sql(statement)
        conn.execute(
            text(
                "INSERT OR IGNORE INTO schema_migrations (version, applied_at) "
                "VALUES (:v, datetime('now'))"
            ),
            {"v": SCHEMA_VERSION},
        )


def init_db(settings: Settings | None = None) -> Engine:
    global _engine, SessionLocal
    settings = settings or get_env_settings()
    _engine = create_db_engine(settings)
    apply_schema(_engine)
    SessionLocal = sessionmaker(bind=_engine, autoflush=False, autocommit=False, future=True)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        return init_db()
    return _engine


def get_session() -> Generator[Session, None, None]:
    if SessionLocal is None:
        init_db()
    assert SessionLocal is not None
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def session_scope() -> Session:
    if SessionLocal is None:
        init_db()
    assert SessionLocal is not None
    return SessionLocal()
