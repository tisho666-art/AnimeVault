"""Parseo de nombres de release: anitopy si está instalado, si no regex."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

INVALID_PATH_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
GROUP_RE = re.compile(r"^\[(?P<group>[^\]]+)\]\s*")
SEASON_EP_RE = re.compile(
    r"(?:S(?P<season>\d{1,2})[ ._-]*E(?P<ep>\d{1,3}))|(?:(?P<ep2>\d{1,3})(?:v\d)?\b)",
    re.IGNORECASE,
)
SXE_RE = re.compile(r"S(?P<season>\d{1,2})\s*[ ._-]*E(?P<ep>\d{1,3})", re.IGNORECASE)
ABS_EP_RE = re.compile(
    r"(?:^|[\s._-])(?:E|EP|Episode)?\s*(?P<ep>\d{1,3})(?:v\d)?(?:$|[\s._\[(-])",
    re.IGNORECASE,
)
BATCH_RE = re.compile(
    r"(?P<start>\d{1,3})\s*[-~]\s*(?P<end>\d{1,3})|batch|complete",
    re.IGNORECASE,
)
RESOLUTION_RE = re.compile(r"(2160p|1080p|720p|480p|4k)", re.IGNORECASE)
YEAR_RE = re.compile(r"\((19|20)\d{2}\)")

AUDIO_PATTERNS = (
    ("ESP", re.compile(r"\b(esp|spanish|español|espanol|castellano|latino)\b", re.IGNORECASE)),
    ("ENG", re.compile(r"\b(eng|english|ingles|inglés)\b", re.IGNORECASE)),
    ("Multi", re.compile(r"\b(multi|dual[\s-]?audio|multiple)\b", re.IGNORECASE)),
    ("RAW", re.compile(r"\b(raw|japanese|jap)\b", re.IGNORECASE)),
)


@dataclass
class ParsedRelease:
    title: str
    anime_title: str | None = None
    season: int | None = None
    episode: int | None = None
    episode_end: int | None = None
    absolute_episode: int | None = None
    is_batch: bool = False
    is_special: bool = False
    resolution: str | None = None
    release_group: str | None = None
    audio_subs: str | None = None
    year: int | None = None
    episode_title: str | None = None
    source: str = "regex"
    extras: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def sanitize_filename(name: str) -> str:
    cleaned = INVALID_PATH_CHARS.sub("", name)
    cleaned = cleaned.replace("\n", " ").replace("\r", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned or "untitled"


def detect_resolution(text: str) -> str | None:
    match = RESOLUTION_RE.search(text)
    if not match:
        return None
    value = match.group(1).lower()
    if value == "4k":
        return "2160p"
    return value


def detect_audio_subs(text: str) -> str | None:
    found: list[str] = []
    for label, pattern in AUDIO_PATTERNS:
        if pattern.search(text):
            found.append(label)
    if "ESP" in found and "ENG" in found:
        return "Multi"
    if found:
        return found[0]
    if re.search(r"\b(sub|subs|subtitled)\b", text, re.IGNORECASE):
        return "ENG"
    return None


def _parse_with_anitopy(filename: str) -> ParsedRelease | None:
    try:
        import anitopy
    except ImportError:
        return None
    try:
        data = anitopy.parse(filename)
    except Exception:
        return None
    if not data:
        return None
    episode_raw = data.get("episode_number")
    episode = None
    episode_end = None
    is_batch = False
    if isinstance(episode_raw, list) and episode_raw:
        try:
            episode = int(str(episode_raw[0]).lstrip("0") or "0")
            episode_end = int(str(episode_raw[-1]).lstrip("0") or "0")
            is_batch = episode_end != episode
        except ValueError:
            episode = None
    elif episode_raw not in (None, ""):
        try:
            episode = int(str(episode_raw).lstrip("0") or "0")
        except ValueError:
            episode = None
    season = None
    if data.get("anime_season") not in (None, ""):
        try:
            season = int(str(data.get("anime_season")).lstrip("0") or "0")
        except ValueError:
            season = None
    year = None
    if data.get("anime_year"):
        try:
            year = int(data["anime_year"])
        except (TypeError, ValueError):
            year = None
    resolution = detect_resolution(str(data.get("video_resolution") or filename))
    special = False
    anime_type = str(data.get("anime_type") or "").upper()
    if anime_type in {"OVA", "ONA", "SPECIAL", "OAD"}:
        special = True
    return ParsedRelease(
        title=filename,
        anime_title=data.get("anime_title"),
        season=season,
        episode=episode,
        episode_end=episode_end,
        absolute_episode=episode if season in (None, 1) else None,
        is_batch=is_batch or bool(BATCH_RE.search(filename) and "batch" in filename.lower()),
        is_special=special,
        resolution=resolution,
        release_group=data.get("release_group"),
        audio_subs=detect_audio_subs(filename),
        year=year,
        episode_title=data.get("episode_title"),
        source="anitopy",
        extras={"anitopy": {k: v for k, v in data.items() if isinstance(v, (str, int, float))}},
    )


def _parse_with_regex(filename: str) -> ParsedRelease:
    stem = Path(filename).stem if "." in Path(filename).name else filename
    text = stem.replace("_", " ")
    group = None
    match_group = GROUP_RE.match(text)
    rest = text
    if match_group:
        group = match_group.group("group").strip()
        rest = text[match_group.end() :]

    season = None
    episode = None
    episode_end = None
    is_batch = False
    sxe = SXE_RE.search(rest)
    if sxe:
        season = int(sxe.group("season"))
        episode = int(sxe.group("ep"))
    else:
        batch = re.search(r"(?P<start>\d{1,3})\s*[-~]\s*(?P<end>\d{1,3})", rest)
        if batch and int(batch.group("end")) > int(batch.group("start")):
            episode = int(batch.group("start"))
            episode_end = int(batch.group("end"))
            is_batch = True
        else:
            # Prefer " - 01 " style absolute numbering.
            abs_match = re.search(r"\s-\s(?P<ep>\d{1,3})(?:v\d)?\b", rest)
            if abs_match:
                episode = int(abs_match.group("ep"))
            else:
                loose = ABS_EP_RE.search(rest)
                if loose:
                    episode = int(loose.group("ep"))

    if re.search(r"\b(batch|complete series|complete)\b", rest, re.IGNORECASE):
        is_batch = True

    year = None
    year_match = YEAR_RE.search(rest)
    if year_match:
        year = int(year_match.group(0).strip("()"))

    special = bool(re.search(r"\b(ova|ona|special|oad|ncop|nced)\b", rest, re.IGNORECASE))
    anime_title = rest
    anime_title = SXE_RE.sub(" ", anime_title)
    anime_title = re.sub(r"\s-\s\d{1,3}(?:v\d)?\b", " ", anime_title)
    anime_title = RESOLUTION_RE.sub(" ", anime_title)
    anime_title = re.sub(r"\[.*?\]|\(.*?\)", " ", anime_title)
    anime_title = re.sub(r"\s+", " ", anime_title).strip(" -.")

    return ParsedRelease(
        title=filename,
        anime_title=anime_title or None,
        season=season if season is not None else (1 if episode is not None and not special else None),
        episode=episode,
        episode_end=episode_end,
        absolute_episode=episode if season in (None, 1) else None,
        is_batch=is_batch,
        is_special=special,
        resolution=detect_resolution(filename),
        release_group=group,
        audio_subs=detect_audio_subs(filename),
        year=year,
        source="regex",
    )


def parse_release_name(filename: str) -> ParsedRelease:
    name = Path(filename).name
    parsed = _parse_with_anitopy(name)
    regex_parsed = _parse_with_regex(name)
    if parsed is None:
        return regex_parsed
    # Completar huecos con regex para no perder resolución, grupo o audio.
    parsed.resolution = parsed.resolution or regex_parsed.resolution
    parsed.release_group = parsed.release_group or regex_parsed.release_group
    parsed.audio_subs = parsed.audio_subs or regex_parsed.audio_subs
    parsed.anime_title = parsed.anime_title or regex_parsed.anime_title
    if parsed.episode is None:
        parsed.episode = regex_parsed.episode
        parsed.absolute_episode = regex_parsed.absolute_episode
    if parsed.season is None:
        parsed.season = regex_parsed.season
    parsed.is_batch = parsed.is_batch or regex_parsed.is_batch
    parsed.is_special = parsed.is_special or regex_parsed.is_special
    parsed.episode_end = parsed.episode_end or regex_parsed.episode_end
    return parsed
