"""Decisiones de ruta FlareSolverr y detección de Cloudflare."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

CLOUDFLARE_HEADER_MARKERS = (
    "cf-ray",
    "cf-mitigated",
    "cf-chl",
    "cf-cache-status",
)

CLOUDFLARE_BODY_MARKERS = (
    "cloudflare",
    "cf-browser-verification",
    "cf-challenge",
    "challenge-platform",
    "just a moment",
    "attention required",
    "checking your browser",
    "enable javascript and cookies to continue",
    "__cf_chl",
    "cdn-cgi/challenge",
)


@dataclass(frozen=True)
class FallbackDecision:
    use_flaresolverr: bool
    reason: str
    cloudflare_detected: bool


def _header_map(headers: Mapping[str, str] | None) -> dict[str, str]:
    if not headers:
        return {}
    return {str(key).lower(): str(value) for key, value in headers.items()}


def detect_cloudflare(
    status: int | None,
    headers: Mapping[str, str] | None = None,
    body: str | None = None,
) -> bool:
    """True si el 403/503 trae firma Cloudflare."""
    if status not in {403, 503}:
        return False
    header_map = _header_map(headers)
    server = header_map.get("server", "").lower()
    if "cloudflare" in server:
        return True
    for marker in CLOUDFLARE_HEADER_MARKERS:
        if marker in header_map:
            return True
    text = (body or "").lower()
    return any(marker in text for marker in CLOUDFLARE_BODY_MARKERS)


def decide_flaresolverr_route(
    *,
    use_flaresolverr: bool,
    cloudflare_fallback: bool,
    flaresolverr_url: str | None,
    direct_status: int | None = None,
    headers: Mapping[str, str] | None = None,
    body: str | None = None,
    already_used_flaresolverr: bool = False,
) -> FallbackDecision:
    """Elige petición directa, FlareSolverr forzado o fallback tras 403/503."""
    url = (flaresolverr_url or "").strip()
    cloudflare = detect_cloudflare(direct_status, headers, body)

    if already_used_flaresolverr:
        return FallbackDecision(False, "already_used_flaresolverr", cloudflare)

    if use_flaresolverr:
        if not url:
            return FallbackDecision(False, "flaresolverr_url_missing", cloudflare)
        return FallbackDecision(True, "indexer_switch", cloudflare)

    if (
        cloudflare_fallback
        and url
        and direct_status in {403, 503}
        and cloudflare
    ):
        return FallbackDecision(True, "cloudflare_fallback", True)

    if direct_status in {403, 503} and not cloudflare:
        return FallbackDecision(False, "http_error_without_cloudflare", False)

    if direct_status in {403, 503} and cloudflare and not cloudflare_fallback:
        return FallbackDecision(False, "cloudflare_fallback_disabled", True)

    if direct_status in {403, 503} and cloudflare and not url:
        return FallbackDecision(False, "flaresolverr_url_missing", True)

    return FallbackDecision(False, "direct", cloudflare)
