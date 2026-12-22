"""Detección y prioridad de idioma: latino/español por defecto, inglés más abajo."""

from __future__ import annotations

import re

LAT_RE = re.compile(
    r"(?:\bLAT(?:INO)?\b|\bES-?LA\b|español\s*latino|espanol\s*latino|spanish\s*latin|latino)",
    re.IGNORECASE,
)
ESP_RE = re.compile(
    r"(?:\bSUB[\s._-]*ESP\b|\bESP\b|\bSPA\b|castellano|español|espanol|\bspanish\b)",
    re.IGNORECASE,
)
ENG_RE = re.compile(r"(?:\bENG\b|english|ingles|inglés|\bSUB[\s._-]*ENG\b)", re.IGNORECASE)
MULTI_RE = re.compile(r"\b(multi|dual[\s-]?audio|multiple)\b", re.IGNORECASE)
RAW_RE = re.compile(r"\b(raw|japanese|jap)\b", re.IGNORECASE)

SPANISH_TAGS = {"LAT", "ESP", "Multi"}


def detect_audio_subs(text: str) -> str | None:
    value = text or ""
    lat = bool(LAT_RE.search(value))
    esp = bool(ESP_RE.search(value))
    eng = bool(ENG_RE.search(value))
    multi = bool(MULTI_RE.search(value))
    if lat and eng:
        return "Multi"
    if lat:
        return "LAT"
    if esp and eng:
        return "Multi"
    if multi:
        return "Multi"
    if esp:
        return "ESP"
    if eng:
        return "ENG"
    if RAW_RE.search(value):
        return "RAW"
    if re.search(r"\b(sub|subs|subtitled)\b", value, re.IGNORECASE):
        return "ENG"
    return None


def language_score(tag: str | None, preference: str | None = "LAT") -> int:
    """Mayor puntuación = mejor coincidencia con la preferencia."""
    pref = (preference or "LAT").strip().upper() or "LAT"
    found = (tag or "").strip().upper()
    if pref == "ENG":
        order = {"ENG": 50, "Multi": 40, "ESP": 20, "LAT": 15, "": 10, "RAW": 0}
        return order.get(found, 5)
    if pref == "RAW":
        order = {"RAW": 50, "": 20, "ENG": 10, "ESP": 8, "LAT": 8, "Multi": 8}
        return order.get(found, 5)
    if pref == "ESP":
        order = {"ESP": 50, "LAT": 45, "Multi": 40, "": 15, "ENG": 10, "RAW": 0}
        return order.get(found, 5)
    # LAT por defecto: latino, luego español, multi, desconocido, inglés, raw.
    order = {"LAT": 50, "ESP": 40, "Multi": 35, "": 15, "ENG": 10, "RAW": 0}
    return order.get(found, 5)


def audio_matches_preference(tag: str | None, preference: str | None) -> bool:
    pref = (preference or "").strip().upper()
    if not pref:
        return True
    found = (tag or "").strip().upper()
    if pref == "LAT":
        # Inglés permitido; RAW no cubre subtítulos en español.
        return found != "RAW"
    if pref == "ESP":
        return found in {"", "ESP", "LAT", "Multi"}
    if pref == "ENG":
        return found in {"", "ENG", "Multi"}
    if pref == "RAW":
        return found in {"", "RAW"}
    if pref == "MULTI":
        return found in {"", "Multi", "LAT", "ESP", "ENG"}
    return found == pref
