from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import PathMapping


def map_library_path(session: Session, client: str, local_path: str | None) -> str | None:
    if not local_path:
        return None
    mappings = (
        session.query(PathMapping)
        .filter(PathMapping.client == client)
        .all()
    )
    chosen: PathMapping | None = None
    for mapping in mappings:
        if local_path.startswith(mapping.local_path) and (
            chosen is None or len(mapping.local_path) > len(chosen.local_path)
        ):
            chosen = mapping
    if chosen is None:
        return local_path
    return chosen.remote_path + local_path[len(chosen.local_path) :]
