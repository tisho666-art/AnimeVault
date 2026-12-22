"""Localiza subtítulos .ass/.srt y calcula el sufijo de idioma."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

SUB_EXTS = {".ass", ".srt"}
LANG_MAP = {
    "es": "es",
    "spa": "es",
    "esp": "es",
    "spanish": "es",
    "español": "es",
    "espanol": "es",
    "lat": "es",
    "en": "en",
    "eng": "en",
    "english": "en",
    "ja": "ja",
    "jp": "ja",
    "jpn": "ja",
    "pt": "pt",
    "por": "pt",
    "fr": "fr",
    "fre": "fr",
    "de": "de",
    "ger": "de",
    "it": "it",
    "ita": "it",
}


@dataclass
class SubtitleMatch:
    path: Path
    format: str
    language_suffix: str


def detect_language_suffix(filename: str) -> str:
    stem = Path(filename).stem.lower()
    parts = re.split(r"[.\-_ \[\]]+", stem)
    for part in reversed(parts):
        if part in LANG_MAP:
            return LANG_MAP[part]
    match = re.search(r"\.([a-z]{2,3})$", Path(filename).stem.lower())
    if match and match.group(1) in LANG_MAP:
        return LANG_MAP[match.group(1)]
    return "und"


def find_sidecar_subtitles(video_path: Path) -> list[SubtitleMatch]:
    video_path = Path(video_path)
    folder = video_path.parent
    stem = video_path.stem.lower()
    matches: list[SubtitleMatch] = []
    if not folder.is_dir():
        return matches
    for candidate in folder.iterdir():
        if not candidate.is_file() or candidate.suffix.lower() not in SUB_EXTS:
            continue
        cand_stem = candidate.stem.lower()
        if cand_stem == stem or cand_stem.startswith(stem + ".") or cand_stem.startswith(stem + " "):
            matches.append(
                SubtitleMatch(
                    path=candidate,
                    format=candidate.suffix.lower().lstrip("."),
                    language_suffix=detect_language_suffix(candidate.name),
                )
            )
    matches.sort(key=lambda item: item.path.name)
    return matches


def subtitle_destination(video_destination: Path, match: SubtitleMatch) -> Path:
    return video_destination.with_name(
        f"{video_destination.stem}.{match.language_suffix}.{match.format}"
    )
