"""Reglas por serie: resolución, grupos y palabras."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.library.language import audio_matches_preference
from app.library.parser import parse_release_name


def parse_word_list(value: str | list[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            return [str(item).strip() for item in data if str(item).strip()]
    return [part.strip() for part in re.split(r"[,;\n]", text) if part.strip()]


def dump_word_list(values: list[str] | str | None) -> str | None:
    items = parse_word_list(values)
    if not items:
        return None
    return json.dumps(items, ensure_ascii=False)


def _norm(value: str | None) -> str:
    return (value or "").strip().lower()


def _contains_word(haystack: str, word: str) -> bool:
    needle = word.strip()
    if not needle:
        return False
    if " " in needle:
        return needle.lower() in haystack.lower()
    return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack, re.IGNORECASE) is not None


@dataclass
class SeriesRules:
    preferred_resolution: str | None = None
    allowed_groups: list[str] = field(default_factory=list)
    blocked_groups: list[str] = field(default_factory=list)
    required_words: list[str] = field(default_factory=list)
    excluded_words: list[str] = field(default_factory=list)
    preferred_audio_subs: str | None = None

    @classmethod
    def from_library_item(cls, item: Any) -> "SeriesRules":
        return cls(
            preferred_resolution=(item.preferred_resolution or "").strip() or None,
            allowed_groups=parse_word_list(item.allowed_groups),
            blocked_groups=parse_word_list(item.blocked_groups),
            required_words=parse_word_list(item.required_words),
            excluded_words=parse_word_list(item.excluded_words),
            preferred_audio_subs=(item.preferred_audio_subs or "").strip() or "LAT",
        )


@dataclass
class RuleDecision:
    accepted: bool
    reasons: list[str] = field(default_factory=list)
    resolution: str | None = None
    release_group: str | None = None
    audio_subs: str | None = None
    episode: int | None = None
    is_batch: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "reasons": self.reasons,
            "resolution": self.resolution,
            "release_group": self.release_group,
            "audio_subs": self.audio_subs,
            "episode": self.episode,
            "is_batch": self.is_batch,
        }


def evaluate_release(title: str, rules: SeriesRules, extra: dict[str, Any] | None = None) -> RuleDecision:
    extra = extra or {}
    parsed = parse_release_name(title)
    resolution = extra.get("resolution") or parsed.resolution
    group = extra.get("release_group") or parsed.release_group
    audio = extra.get("audio_subs") or parsed.audio_subs
    reasons: list[str] = []

    preferred = _norm(rules.preferred_resolution)
    if preferred:
        found = _norm(resolution)
        if found != preferred:
            reasons.append(f"resolución {resolution or 'desconocida'} distinta de {rules.preferred_resolution}")

    group_norm = _norm(group)
    allowed = {_norm(item) for item in rules.allowed_groups}
    blocked = {_norm(item) for item in rules.blocked_groups}
    if allowed and group_norm not in allowed:
        reasons.append(f"grupo {group or 'desconocido'} no está en la lista permitida")
    if blocked and group_norm and group_norm in blocked:
        reasons.append(f"grupo {group} está bloqueado")

    for word in rules.required_words:
        if not _contains_word(title, word):
            reasons.append(f"falta la palabra obligatoria «{word}»")
    for word in rules.excluded_words:
        if _contains_word(title, word):
            reasons.append(f"contiene la palabra excluida «{word}»")

    preferred_audio = (rules.preferred_audio_subs or "").strip() or None
    if preferred_audio:
        if not audio_matches_preference(audio, preferred_audio):
            reasons.append(
                f"audio/subs {audio or 'desconocido'} no encaja con {rules.preferred_audio_subs}"
            )

    return RuleDecision(
        accepted=not reasons,
        reasons=reasons,
        resolution=resolution,
        release_group=group,
        audio_subs=audio,
        episode=parsed.episode,
        is_batch=parsed.is_batch,
    )


def matches_rules(title: str, rules: SeriesRules, extra: dict[str, Any] | None = None) -> bool:
    return evaluate_release(title, rules, extra).accepted
