"""Oculta credenciales de indexers en URLs, errores y logs."""

from __future__ import annotations

import re
from typing import Iterable
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

SECRET_QUERY_KEYS = {
    "apikey",
    "api_key",
    "passkey",
    "rsskey",
    "torrent_pass",
    "authkey",
    "token",
    "password",
    "pass",
    "pwd",
    "cookie",
    "uid",
    "key",
}

REDACTED = "********"


def redact_url(url: str | None) -> str:
    text = url or ""
    if not text:
        return ""
    try:
        parsed = urlparse(text)
    except ValueError:
        return text
    pairs = []
    changed = False
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if key.lower() in SECRET_QUERY_KEYS and value:
            pairs.append((key, REDACTED))
            changed = True
        else:
            pairs.append((key, value))
    userinfo = ""
    if parsed.username or parsed.password:
        host = parsed.hostname or ""
        if parsed.port:
            host = f"{host}:{parsed.port}"
        userinfo = f"{REDACTED}@{host}"
        changed = True
        netloc = userinfo
    else:
        netloc = parsed.netloc
    if not changed:
        return text
    return urlunparse(parsed._replace(netloc=netloc, query=urlencode(pairs)))


def redact_text(value: str | None, secrets: Iterable[str | None] = ()) -> str:
    text = value or ""
    for secret in secrets:
        piece = (secret or "").strip()
        if len(piece) >= 3:
            text = text.replace(piece, REDACTED)
    text = redact_url(text) if "://" in text else text
    text = re.sub(
        r"(?i)(apikey|api_key|passkey|password|pass|cookie|token)=([^&\s]+)",
        lambda match: f"{match.group(1)}={REDACTED}",
        text,
    )
    return text


def friendly_network_error(value: str | None) -> str:
    text = value or ""
    lowered = text.lower()
    if (
        "cannot connect" in lowered
        or "connect call failed" in lowered
        or "connection refused" in lowered
    ):
        return "No se pudo conectar. Comprueba que el servicio esté en marcha."
    if "timed out" in lowered or "timeout" in lowered:
        return "Tiempo de espera agotado al contactar el servicio."
    if "ssl" in lowered:
        return "Error de red o TLS al contactar el servicio."
    return text


def indexer_secrets(record) -> list[str]:
    values = []
    for attr in ("api_key", "password", "passkey", "cookie", "username"):
        item = getattr(record, attr, None)
        if item:
            values.append(str(item))
    return values
