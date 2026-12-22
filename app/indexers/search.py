"""Búsqueda paralela: un indexer caído no bloquea al resto."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Iterable

from sqlalchemy.orm import Session

from app.db.models import Indexer, Release
from app.indexers.animetosho import AnimeToshoIndexer
from app.indexers.base import BaseIndexer
from app.indexers.types import ReleaseResult, SearchQuery
from app.indexers.http import HttpClient, make_cache_key
from app.indexers.nyaa import NyaaIndexer
from app.indexers.rss import RssIndexer
from app.indexers.torznab import TorznabIndexer
from app.library.language import language_score
from app.services.settings import SettingsService
from app.timeutil import iso_after, utcnow_iso

INDEXER_TYPES: dict[str, type[BaseIndexer]] = {
    "nyaa": NyaaIndexer,
    "animetosho": AnimeToshoIndexer,
    "rss": RssIndexer,
    "torznab": TorznabIndexer,
}


@dataclass
class IndexerSearchOutcome:
    indexer_id: int | None
    indexer_name: str
    ok: bool
    results: list[ReleaseResult] = field(default_factory=list)
    error: str | None = None


def build_indexer(record: Indexer, http: HttpClient) -> BaseIndexer:
    cls = INDEXER_TYPES.get(record.indexer_type)
    if cls is None:
        raise ValueError(f"Tipo de indexer desconocido: {record.indexer_type}")
    return cls(record, http)


async def _run_one(indexer: BaseIndexer, query: SearchQuery) -> list[ReleaseResult]:
    return await indexer.search(query)


async def gather_indexer_searches(
    indexers: Iterable[BaseIndexer],
    query: SearchQuery,
) -> list[IndexerSearchOutcome]:
    indexer_list = list(indexers)
    raw = await asyncio.gather(
        *[_run_one(indexer, query) for indexer in indexer_list],
        return_exceptions=True,
    )
    outcomes: list[IndexerSearchOutcome] = []
    for indexer, item in zip(indexer_list, raw, strict=True):
        if isinstance(item, Exception):
            outcomes.append(
                IndexerSearchOutcome(
                    indexer_id=getattr(indexer.record, "id", None),
                    indexer_name=indexer.name,
                    ok=False,
                    error=str(item),
                )
            )
        else:
            outcomes.append(
                IndexerSearchOutcome(
                    indexer_id=getattr(indexer.record, "id", None),
                    indexer_name=indexer.name,
                    ok=True,
                    results=item,
                )
            )
    return outcomes


def persist_releases(session: Session, indexer_id: int, results: list[ReleaseResult]) -> None:
    import json

    now = utcnow_iso()
    expires = iso_after(900)
    for item in results:
        row = (
            session.query(Release)
            .filter(Release.indexer_id == indexer_id, Release.guid == item.guid)
            .one_or_none()
        )
        payload = dict(
            title=item.title,
            info_hash=item.info_hash,
            magnet_uri=item.magnet_uri,
            download_url=item.download_url,
            size_bytes=item.size_bytes,
            seeders=item.seeders,
            leechers=item.leechers,
            published_at=item.published_at,
            resolution=item.resolution,
            audio_subs=item.audio_subs,
            release_group=item.release_group,
            parsed_json=json.dumps(item.parsed, ensure_ascii=False) if item.parsed else None,
            fetched_at=now,
            expires_at=expires,
        )
        if row is None:
            session.add(Release(indexer_id=indexer_id, guid=item.guid, **payload))
        else:
            for key, value in payload.items():
                setattr(row, key, value)
    session.flush()


async def search_indexers(
    session: Session,
    http: HttpClient,
    query: SearchQuery,
    indexer_ids: list[int] | None = None,
    use_cache: bool = True,
) -> dict:
    records = session.query(Indexer).filter(Indexer.enabled == 1).order_by(Indexer.priority.asc()).all()
    if indexer_ids:
        wanted = set(indexer_ids)
        records = [row for row in records if row.id in wanted]
    preference = query.language_preference or SettingsService(session).get("preferred_audio_subs") or "LAT"
    query.language_preference = preference
    cache_key = make_cache_key(
        {
            "title": query.title,
            "group": query.group,
            "resolution": query.resolution,
            "audio_subs": query.audio_subs,
            "sort_by": query.sort_by,
            "language_preference": preference,
            "indexers": [row.id for row in records],
        }
    )
    if use_cache:
        cached = http.cache_get(cache_key)
        if cached is not None:
            cached["cached"] = True
            return cached

    built: list[BaseIndexer] = []
    skipped: list[IndexerSearchOutcome] = []
    for record in records:
        try:
            built.append(build_indexer(record, http))
        except Exception as exc:
            skipped.append(
                IndexerSearchOutcome(
                    indexer_id=record.id,
                    indexer_name=record.name,
                    ok=False,
                    error=str(exc),
                )
            )

    outcomes = await gather_indexer_searches(built, query)
    outcomes.extend(skipped)

    combined: list[ReleaseResult] = []
    errors: list[dict] = []
    now = utcnow_iso()
    for outcome in outcomes:
        record = next((row for row in records if row.id == outcome.indexer_id), None)
        if outcome.ok:
            combined.extend(outcome.results)
            if record is not None:
                record.last_success_at = now
                record.last_error = None
                persist_releases(session, record.id, outcome.results)
        else:
            from app.indexers.secrets import indexer_secrets, redact_text

            safe_error = redact_text(outcome.error, indexer_secrets(record) if record is not None else [])
            errors.append({"indexer": outcome.indexer_name, "error": safe_error})
            if record is not None:
                record.last_error = safe_error
    session.flush()

    if query.sort_by == "date":
        combined.sort(
            key=lambda item: (language_score(item.audio_subs, preference), item.published_at or ""),
            reverse=True,
        )
    else:
        combined.sort(
            key=lambda item: (language_score(item.audio_subs, preference), item.seeders or 0),
            reverse=True,
        )

    payload = {
        "query": query.__dict__,
        "results": [item.to_dict() for item in combined],
        "errors": errors,
        "cached": False,
    }
    http.cache_set(
        cache_key,
        payload,
        indexer_id=None,
        query_title=query.title,
        query_group=query.group,
        filter_resolution=query.resolution or None,
        filter_audio_subs=query.audio_subs or None,
        sort_by=query.sort_by,
    )
    return payload
