"""Plantillas de carpeta y nombre de fichero."""

from __future__ import annotations

from pathlib import Path

from app.library.parser import ParsedRelease, sanitize_filename

DEFAULT_TEMPLATE = "{Titulo} - S{temp:02d}E{ep:02d} [{calidad}].{ext}"
EPISODE_TITLE_TEMPLATE = "{Titulo} - S{temp:02d}E{ep:02d} - {titulo_episodio}.{ext}"


def series_folder_name(
    official_title: str,
    year: int | None,
    folder_id_suffix: str = "",
    tvdb_id: int | None = None,
    tmdb_id: int | None = None,
) -> str:
    title = sanitize_filename(official_title)
    base = f"{title} ({year})" if year else title
    suffix = (folder_id_suffix or "").strip().lower()
    if suffix == "tvdb" and tvdb_id:
        base = f"{base} [tvdbid-{tvdb_id}]"
    elif suffix == "tmdb" and tmdb_id:
        base = f"{base} [tmdbid-{tmdb_id}]"
    return sanitize_filename(base)


def season_folder_name(parsed: ParsedRelease, library_season: int = 1) -> str:
    if parsed.is_special:
        return "Specials"
    season = parsed.season or library_season or 1
    if season <= 0:
        return "Specials"
    return f"Season {season:02d}"


def render_filename(
    template: str,
    *,
    title: str,
    season: int,
    episode: int,
    quality: str,
    ext: str,
    episode_title: str = "",
    group: str = "",
) -> str:
    values = {
        "Titulo": sanitize_filename(title),
        "temp": season,
        "ep": episode,
        "calidad": quality or "unknown",
        "ext": ext.lstrip("."),
        "titulo_episodio": sanitize_filename(episode_title) if episode_title else "",
        "grupo": sanitize_filename(group) if group else "",
    }
    try:
        rendered = template.format(**values)
    except (KeyError, ValueError):
        rendered = DEFAULT_TEMPLATE.format(**values)
    rendered = rendered.replace(" - .", ".").replace(" []", "")
    name = sanitize_filename(rendered)
    if not name.lower().endswith(f".{values['ext'].lower()}"):
        name = f"{name}.{values['ext']}"
    return name


def destination_path(
    library_dir: Path,
    *,
    official_title: str,
    year: int | None,
    parsed: ParsedRelease,
    source_path: Path,
    template: str,
    library_season: int = 1,
    folder_id_suffix: str = "",
    tvdb_id: int | None = None,
    tmdb_id: int | None = None,
    episode_title: str = "",
) -> Path:
    folder = series_folder_name(official_title, year, folder_id_suffix, tvdb_id, tmdb_id)
    season_dir = season_folder_name(parsed, library_season)
    season_number = 0 if season_dir == "Specials" else (parsed.season or library_season or 1)
    episode_number = parsed.episode or parsed.absolute_episode or 0
    filename = render_filename(
        template or DEFAULT_TEMPLATE,
        title=official_title,
        season=season_number,
        episode=episode_number,
        quality=parsed.resolution or "",
        ext=source_path.suffix.lstrip(".") or "mkv",
        episode_title=episode_title or parsed.episode_title or "",
        group=parsed.release_group or "",
    )
    return Path(library_dir) / folder / season_dir / filename
