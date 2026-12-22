from __future__ import annotations

from abc import ABC, abstractmethod

from app.db.models import Indexer
from app.indexers.credentials import request_auth, request_headers, with_passkey
from app.indexers.http import HttpClient
from app.indexers.normalize import apply_filters, enrich_release
from app.indexers.types import ReleaseResult, SearchQuery


class BaseIndexer(ABC):
    indexer_type: str = "base"

    def __init__(self, record: Indexer, http: HttpClient) -> None:
        self.record = record
        self.http = http

    @property
    def name(self) -> str:
        return self.record.name

    async def fetch(self, url: str, query: str | None = None):
        return await self.http.fetch(
            with_passkey(url, getattr(self.record, "passkey", None)),
            indexer_id=self.record.id,
            query=query,
            use_flaresolverr=bool(self.record.use_flaresolverr),
            cloudflare_fallback=bool(self.record.cloudflare_fallback),
            headers=request_headers(self.record),
            auth=request_auth(self.record),
        )

    @abstractmethod
    async def search(self, query: SearchQuery) -> list[ReleaseResult]:
        raise NotImplementedError

    def finalize(self, results: list[ReleaseResult], query: SearchQuery) -> list[ReleaseResult]:
        enriched = [enrich_release(item) for item in results]
        for item in enriched:
            item.indexer = self.name
            item.indexer_id = self.record.id
        return apply_filters(enriched, query)
