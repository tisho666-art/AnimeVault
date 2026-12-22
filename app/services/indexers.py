"""Alta, edición y prueba de indexers. Las credenciales no salen en los logs."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.db.models import Indexer
from app.indexers.credentials import (
    BUILTIN_INDEXERS,
    IndexerConfigError,
    apply_secret,
    normalize_privacy,
    public_indexer_view,
    validate_credentials,
)
from app.indexers.http import HttpClient, HttpClientError
from app.indexers.rss import build_rss_url
from app.indexers.search import build_indexer
from app.indexers.secrets import friendly_network_error, indexer_secrets, redact_text
from app.indexers.torznab import build_torznab_url
from app.indexers.types import SearchQuery
from app.services.logs import write_module_log
from app.timeutil import utcnow_iso

ALLOWED_TYPES = {"nyaa", "animetosho", "rss", "torznab"}


def _blank_to_none(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


class IndexerService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_public(self) -> list[dict[str, Any]]:
        rows = self.session.query(Indexer).order_by(Indexer.priority.asc()).all()
        return [public_indexer_view(row) for row in rows]

    def create(self, values: dict[str, Any]) -> Indexer:
        name = str(values.get("name") or "").strip()
        indexer_type = str(values.get("indexer_type") or "").strip().lower()
        base_url = str(values.get("base_url") or "").strip()
        if not name or not base_url:
            raise IndexerConfigError("Nombre y URL son obligatorios.")
        if indexer_type not in ALLOWED_TYPES:
            raise IndexerConfigError("Tipo de indexer no válido. Usa RSS, Torznab, Nyaa o AnimeTosho.")
        if self.session.query(Indexer).filter(Indexer.name == name).one_or_none():
            raise IndexerConfigError("Ya existe un indexer con ese nombre.")
        privacy = normalize_privacy(str(values.get("privacy") or "public"))
        payload = {
            "api_key": _blank_to_none(values.get("api_key")),
            "username": _blank_to_none(values.get("username")),
            "password": _blank_to_none(values.get("password")),
            "passkey": _blank_to_none(values.get("passkey")),
            "cookie": _blank_to_none(values.get("cookie")),
        }
        validate_credentials(privacy, payload)
        now = utcnow_iso()
        row = Indexer(
            name=name,
            indexer_type=indexer_type,
            enabled=1 if str(values.get("enabled", "1")).lower() not in {"0", "false", "off"} else 0,
            priority=int(values.get("priority") or 80),
            base_url=base_url,
            extra_params=_blank_to_none(values.get("extra_params")),
            categories=_blank_to_none(values.get("categories")),
            privacy=privacy,
            use_flaresolverr=1 if values.get("use_flaresolverr") else 0,
            cloudflare_fallback=0 if str(values.get("cloudflare_fallback", "1")).lower() in {"0", "false"} else 1,
            created_at=now,
            updated_at=now,
            **payload,
        )
        self.session.add(row)
        self.session.flush()
        write_module_log(
            self.session,
            "indexer",
            f"Indexer «{row.name}» creado ({row.privacy}, {row.indexer_type})",
        )
        return row

    def update(self, indexer_id: int, values: dict[str, Any]) -> Indexer:
        row = self.session.get(Indexer, indexer_id)
        if row is None:
            raise IndexerConfigError("Indexer no encontrado")
        if "name" in values and str(values.get("name") or "").strip():
            new_name = str(values.get("name")).strip()
            if row.name in BUILTIN_INDEXERS and new_name != row.name:
                raise IndexerConfigError("Nyaa y AnimeTosho conservan su nombre.")
            clash = (
                self.session.query(Indexer)
                .filter(Indexer.name == new_name, Indexer.id != row.id)
                .one_or_none()
            )
            if clash:
                raise IndexerConfigError("Ya existe un indexer con ese nombre.")
            row.name = new_name
        if "indexer_type" in values and str(values.get("indexer_type") or "").strip():
            indexer_type = str(values.get("indexer_type")).strip().lower()
            if indexer_type not in ALLOWED_TYPES:
                raise IndexerConfigError("Tipo de indexer no válido.")
            if row.name in BUILTIN_INDEXERS and indexer_type != row.indexer_type:
                raise IndexerConfigError("Nyaa y AnimeTosho conservan su tipo.")
            row.indexer_type = indexer_type
        if "base_url" in values and values.get("base_url") is not None:
            row.base_url = str(values.get("base_url") or "").strip()
        if "priority" in values and str(values.get("priority") or "").strip():
            row.priority = int(values.get("priority"))
        if "enabled" in values:
            row.enabled = 1 if values.get("enabled") in {True, 1, "1", "on", "true", "si", "sí"} else 0
        if "use_flaresolverr" in values:
            row.use_flaresolverr = 1 if values.get("use_flaresolverr") in {True, 1, "1", "on", "true"} else 0
        if "cloudflare_fallback" in values:
            row.cloudflare_fallback = (
                1 if values.get("cloudflare_fallback") in {True, 1, "1", "on", "true"} else 0
            )
        if "extra_params" in values:
            row.extra_params = _blank_to_none(values.get("extra_params"))
        if "categories" in values:
            row.categories = _blank_to_none(values.get("categories"))
        if "username" in values:
            row.username = _blank_to_none(values.get("username"))
        for field in ("api_key", "password", "passkey", "cookie"):
            if field in values:
                setattr(row, field, apply_secret(getattr(row, field), str(values.get(field) or "")))
        if "privacy" in values and str(values.get("privacy") or "").strip():
            row.privacy = normalize_privacy(str(values.get("privacy")))
        validate_credentials(
            row.privacy or "public",
            {
                "api_key": row.api_key,
                "username": row.username,
                "password": row.password,
                "passkey": row.passkey,
                "cookie": row.cookie,
            },
        )
        row.updated_at = utcnow_iso()
        self.session.flush()
        write_module_log(self.session, "indexer", f"Indexer «{row.name}» actualizado")
        return row

    def delete(self, indexer_id: int) -> None:
        row = self.session.get(Indexer, indexer_id)
        if row is None:
            raise IndexerConfigError("Indexer no encontrado")
        if row.name in BUILTIN_INDEXERS:
            raise IndexerConfigError("Nyaa y AnimeTosho no se pueden eliminar. Puedes desactivarlos.")
        name = row.name
        self.session.delete(row)
        self.session.flush()
        write_module_log(self.session, "indexer", f"Indexer «{name}» eliminado")

    async def test_connection(self, indexer_id: int, http: HttpClient) -> dict[str, Any]:
        row = self.session.get(Indexer, indexer_id)
        if row is None:
            raise IndexerConfigError("Indexer no encontrado")
        query = SearchQuery(title="")
        if row.indexer_type == "torznab":
            url = build_torznab_url(row.base_url, query, row.api_key, row.extra_params, row.categories)
            url = url.replace("t=search", "t=caps") if "t=search" in url else url
        elif row.indexer_type == "rss":
            url = build_rss_url(row.base_url, query, row.extra_params)
        else:
            indexer = build_indexer(row, http)
            url = row.base_url
            if row.indexer_type == "nyaa":
                url = "https://nyaa.si/?page=rss"
            elif row.indexer_type == "animetosho":
                url = row.base_url or "https://feed.animetosho.org/json"
            del indexer
        from app.indexers.credentials import request_auth, request_headers, with_passkey

        url = with_passkey(url, row.passkey)
        try:
            response = await http.fetch(
                url,
                indexer_id=row.id,
                query="prueba",
                use_flaresolverr=bool(row.use_flaresolverr),
                cloudflare_fallback=bool(row.cloudflare_fallback),
                retries=1,
                headers=request_headers(row),
                auth=request_auth(row),
            )
        except HttpClientError as exc:
            message = friendly_network_error(redact_text(str(exc), indexer_secrets(row)))
            row.last_error = message
            row.updated_at = utcnow_iso()
            self.session.flush()
            write_module_log(self.session, "indexer", f"Prueba de «{row.name}» fallida: {message}", "error")
            return {"ok": False, "error": message}
        ok = 200 <= response.status < 400 and bool(response.body.strip())
        if ok:
            row.last_success_at = utcnow_iso()
            row.last_error = None
            write_module_log(self.session, "indexer", f"Prueba de «{row.name}» correcta")
        else:
            row.last_error = f"HTTP {response.status}"
            write_module_log(
                self.session,
                "indexer",
                f"Prueba de «{row.name}» fallida: HTTP {response.status}",
                "error",
            )
        row.updated_at = utcnow_iso()
        self.session.flush()
        return {"ok": ok, "status": response.status, "error": None if ok else row.last_error}
