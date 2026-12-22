"""Filtros y normalización de releases."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from app.indexers.types import ReleaseResult, SearchQuery
from app.library.language import detect_audio_subs, language_score
from app.library.parser import parse_release_name

SIZE_RE = re.compile(
    r"(?P<num>\d+(?:[.,]\d+)?)\s*(?P<unit>bytes?|[kmgt]i?b)",
    re.IGNORECASE,
)


def parse_size(value: str | int | float | None) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    match = SIZE_RE.search(text.replace(",", "."))
    if not match:
        return None
    number = float(match.group("num"))
    unit = match.group("unit").lower()
    multipliers = {
        "b": 1,
        "byte": 1,
        "bytes": 1,
        "kb": 1000,
        "kib": 1024,
        "mb": 1000**2,
        "mib": 1024**2,
        "gb": 1000**3,
        "gib": 1024**3,
        "tb": 1000**4,
        "tib": 1024**4,
    }
    return int(number * multipliers.get(unit, 1))


def parse_datetime(value: str | int | float | None) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc).replace(microsecond=0).isoformat().replace(
            "+00:00", "Z"
        )
    text = str(value).strip()
    try:
        parsed = parsedate_to_datetime(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except ValueError:
        return text


def magnet_from_hash(info_hash: str, title: str) -> str:
    from urllib.parse import quote

    return f"magnet:?xt=urn:btih:{info_hash}&dn={quote(title)}"


def enrich_release(result: ReleaseResult) -> ReleaseResult:
    parsed = parse_release_name(result.title)
    result.resolution = result.resolution or parsed.resolution
    result.audio_subs = result.audio_subs or parsed.audio_subs or detect_audio_subs(result.title)
    result.release_group = result.release_group or parsed.release_group
    result.parsed = parsed.to_dict()
    if result.info_hash and not result.magnet_uri:
        result.magnet_uri = magnet_from_hash(result.info_hash, result.title)
    return result


def apply_filters(results: list[ReleaseResult], query: SearchQuery) -> list[ReleaseResult]:
    filtered: list[ReleaseResult] = []
    title = (query.title or "").strip().lower()
    group = (query.group or "").strip().lower()
    resolution = (query.resolution or "").strip().lower()
    audio = (query.audio_subs or "").strip().upper()
    for item in results:
        haystack = item.title.lower()
        if title and title not in haystack:
            # El indexer ya buscó; no descartar si el título oficial no aparece literal.
            pass
        if group:
            group_value = (item.release_group or "").lower()
            if group not in group_value and group not in haystack:
                continue
        if resolution and (item.resolution or "").lower() != resolution:
            continue
        if audio and (item.audio_subs or "").upper() != audio:
            continue
        filtered.append(item)
    preference = query.language_preference or "LAT"
    if query.sort_by == "date":
        filtered.sort(
            key=lambda item: (
                language_score(item.audio_subs, preference),
                item.published_at or "",
            ),
            reverse=True,
        )
    else:
        filtered.sort(
            key=lambda item: (
                language_score(item.audio_subs, preference),
                item.seeders or 0,
            ),
            reverse=True,
        )
    return filtered
