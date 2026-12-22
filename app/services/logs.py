from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import ModuleLog
from app.timeutil import utcnow_iso


def write_module_log(
    session: Session,
    module: str,
    message: str,
    level: str = "info",
    details: dict[str, Any] | None = None,
) -> None:
    session.add(
        ModuleLog(
            module=module,
            level=level,
            message=message,
            details_json=json.dumps(details, ensure_ascii=False) if details else None,
            created_at=utcnow_iso(),
        )
    )
    session.flush()
