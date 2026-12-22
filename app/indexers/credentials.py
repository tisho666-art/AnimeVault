"""Credenciales y cabeceras de indexers públicos, semi-privados y privados."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import aiohttp

from app.db.models import Indexer

PRIVACY_LEVELS = {"public", "semi_private", "private"}
BUILTIN_INDEXERS = {"Nyaa.si", "AnimeTosho"}
SECRET_FIELDS = ("api_key", "password", "passkey", "cookie")
REDACTED = "********"


class IndexerConfigError(ValueError):
    pass


def normalize_privacy(value: str | None) -> str:
    privacy = (value or "public").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "publico": "public",
        "público": "public",
        "semi": "semi_private",
        "semiprivado": "semi_private",
        "semi_privado": "semi_private",
        "privado": "private",
    }
    privacy = aliases.get(privacy, privacy)
    if privacy not in PRIVACY_LEVELS:
        raise IndexerConfigError("El tipo de acceso debe ser público, semi-privado o privado.")
    return privacy


def _has_secret(record: Indexer | dict[str, Any], field: str) -> bool:
    if isinstance(record, dict):
        return bool(str(record.get(field) or "").strip())
    return bool(str(getattr(record, field, None) or "").strip())


def validate_credentials(privacy: str, values: dict[str, Any]) -> None:
    privacy = normalize_privacy(privacy)
    if privacy == "public":
        return
    has_key = _has_secret(values, "api_key") or _has_secret(values, "passkey")
    has_login = _has_secret(values, "username") and _has_secret(values, "password")
    has_cookie = _has_secret(values, "cookie")
    if privacy == "semi_private" and not (has_key or has_cookie or has_login):
        raise IndexerConfigError(
            "Un indexer semi-privado necesita API key, passkey, cookie o usuario y contraseña."
        )
    if privacy == "private" and not (has_key or has_cookie or has_login):
        raise IndexerConfigError(
            "Un indexer privado necesita credenciales: API key, passkey, cookie o usuario y contraseña."
        )


def apply_secret(current: str | None, incoming: str | None) -> str | None:
    text = (incoming or "").strip()
    if not text or text == REDACTED:
        return current
    return text


def request_headers(record: Indexer) -> dict[str, str]:
    headers: dict[str, str] = {}
    cookie = (record.cookie or "").strip()
    if cookie:
        headers["Cookie"] = cookie
    return headers


def request_auth(record: Indexer) -> aiohttp.BasicAuth | None:
    username = (record.username or "").strip()
    if not username:
        return None
    return aiohttp.BasicAuth(username, record.password or "")


def with_passkey(url: str, passkey: str | None) -> str:
    key = (passkey or "").strip()
    if not key:
        return url
    parsed = urlparse(url)
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    params.setdefault("passkey", key)
    return urlunparse(parsed._replace(query=urlencode(params)))


def public_indexer_view(record: Indexer) -> dict[str, Any]:
    return {
        "id": record.id,
        "name": record.name,
        "indexer_type": record.indexer_type,
        "enabled": bool(record.enabled),
        "priority": record.priority,
        "base_url": record.base_url,
        "privacy": record.privacy or "public",
        "username": record.username or "",
        "api_key": REDACTED if record.api_key else "",
        "password": REDACTED if record.password else "",
        "passkey": REDACTED if record.passkey else "",
        "cookie": REDACTED if record.cookie else "",
        "extra_params": record.extra_params or "",
        "categories": record.categories or "",
        "use_flaresolverr": bool(record.use_flaresolverr),
        "cloudflare_fallback": bool(record.cloudflare_fallback),
        "last_success_at": record.last_success_at,
        "last_error": record.last_error,
        "builtin": record.name in BUILTIN_INDEXERS,
    }
