from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class SearchQuery:
    title: str = ""
    group: str = ""
    resolution: str = ""
    audio_subs: str = ""
    sort_by: str = "seeders"
    language_preference: str = "LAT"

    def as_text(self) -> str:
        parts = [self.title.strip(), self.group.strip(), self.resolution.strip()]
        return " ".join(part for part in parts if part)


@dataclass
class ReleaseResult:
    guid: str
    title: str
    indexer: str
    indexer_id: int | None = None
    info_hash: str | None = None
    magnet_uri: str | None = None
    download_url: str | None = None
    size_bytes: int | None = None
    seeders: int | None = None
    leechers: int | None = None
    published_at: str | None = None
    resolution: str | None = None
    audio_subs: str | None = None
    release_group: str | None = None
    parsed: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReleaseResult":
        known = {key: data.get(key) for key in cls.__dataclass_fields__}
        known["parsed"] = data.get("parsed") or {}
        return cls(**known)  # type: ignore[arg-type]
