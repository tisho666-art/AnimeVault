import asyncio

import pytest

from app.indexers.base import BaseIndexer
from app.indexers.types import ReleaseResult, SearchQuery
from app.indexers.search import gather_indexer_searches


class DummyRecord:
    def __init__(self, indexer_id: int, name: str) -> None:
        self.id = indexer_id
        self.name = name


class OkIndexer(BaseIndexer):
    def __init__(self, indexer_id: int, name: str, title: str) -> None:
        self.record = DummyRecord(indexer_id, name)  # type: ignore[assignment]
        self.http = None  # type: ignore[assignment]
        self._title = title

    @property
    def name(self) -> str:
        return self.record.name

    async def search(self, query: SearchQuery) -> list[ReleaseResult]:
        await asyncio.sleep(0.01)
        return [
            ReleaseResult(
                guid=f"{self.record.id}-1",
                title=self._title,
                indexer=self.name,
                indexer_id=self.record.id,
                seeders=10,
            )
        ]


class FailingIndexer(BaseIndexer):
    def __init__(self, indexer_id: int, name: str) -> None:
        self.record = DummyRecord(indexer_id, name)  # type: ignore[assignment]
        self.http = None  # type: ignore[assignment]

    @property
    def name(self) -> str:
        return self.record.name

    async def search(self, query: SearchQuery) -> list[ReleaseResult]:
        await asyncio.sleep(0.01)
        raise RuntimeError("indexer caído")


@pytest.mark.asyncio
async def test_one_failed_indexer_does_not_block_the_rest():
    query = SearchQuery(title="frieren")
    outcomes = await gather_indexer_searches(
        [
            OkIndexer(1, "Nyaa.si", "[SubsPlease] Frieren - 01 [1080p]"),
            FailingIndexer(2, "AnimeTosho"),
            OkIndexer(3, "RSS", "[Group] Frieren - 02 [720p]"),
        ],
        query,
    )
    assert len(outcomes) == 3
    ok = [item for item in outcomes if item.ok]
    failed = [item for item in outcomes if not item.ok]
    assert len(ok) == 2
    assert len(failed) == 1
    assert failed[0].indexer_name == "AnimeTosho"
    assert "caído" in (failed[0].error or "")
    titles = [result.title for item in ok for result in item.results]
    assert any("01" in title for title in titles)
    assert any("02" in title for title in titles)


@pytest.mark.asyncio
async def test_all_indexers_failing_returns_errors_only():
    outcomes = await gather_indexer_searches(
        [FailingIndexer(1, "Nyaa.si"), FailingIndexer(2, "Torznab")],
        SearchQuery(title="x"),
    )
    assert all(not item.ok for item in outcomes)
    assert {item.indexer_name for item in outcomes} == {"Nyaa.si", "Torznab"}
