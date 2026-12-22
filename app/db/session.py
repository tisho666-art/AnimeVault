"""Motor SQLite (o DATABASE_URL) y arranque del esquema."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_env_settings

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 2

_engine: Engine | None = None
SessionLocal: sessionmaker[Session] | None = None

INDEXER_V2_COLUMNS = {
    "privacy": "TEXT NOT NULL DEFAULT 'public'",
    "username": "TEXT",
    "password": "TEXT",
    "passkey": "TEXT",
    "cookie": "TEXT",
}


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


def _sqlite_columns(conn, table: str) -> set[str]:
    rows = conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
    return {str(row[1]) for row in rows}


def _applied_versions(conn) -> set[int]:
    existing = conn.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'")
    ).fetchone()
    if not existing:
        return set()
    rows = conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
    return {int(row[0]) for row in rows}


def _run_schema_sql(conn, engine: Engine) -> None:
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    statements = [part.strip() for part in sql.split(";") if part.strip()]
    for statement in statements:
        if statement.upper().startswith("PRAGMA"):
            if engine.dialect.name == "sqlite":
                conn.exec_driver_sql(statement)
            continue
        conn.exec_driver_sql(statement)


def _migrate_v2(conn) -> None:
    if "indexers" not in {
        row[0]
        for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()
    }:
        return
    columns = _sqlite_columns(conn, "indexers")
    for name, decl in INDEXER_V2_COLUMNS.items():
        if name not in columns:
            conn.exec_driver_sql(f"ALTER TABLE indexers ADD COLUMN {name} {decl}")
    conn.exec_driver_sql(
        "UPDATE indexers SET privacy = 'public' WHERE privacy IS NULL OR trim(privacy) = ''"
    )


def apply_schema(engine: Engine) -> None:
    with engine.begin() as conn:
        if engine.dialect.name == "sqlite":
            conn.exec_driver_sql("PRAGMA foreign_keys = ON")
        applied = _applied_versions(conn) if engine.dialect.name == "sqlite" else set()
        if 1 not in applied:
            _run_schema_sql(conn, engine)
            conn.execute(
                text(
                    "INSERT OR IGNORE INTO schema_migrations (version, applied_at) "
                    "VALUES (1, datetime('now'))"
                )
            )
            applied.add(1)
        if engine.dialect.name == "sqlite" and 2 not in applied:
            _migrate_v2(conn)
            conn.execute(
                text(
                    "INSERT OR IGNORE INTO schema_migrations (version, applied_at) "
                    "VALUES (2, datetime('now'))"
                )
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
