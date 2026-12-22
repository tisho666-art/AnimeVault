from pathlib import Path

from app.indexers.animetosho import parse_animetosho_json
from app.indexers.normalize import parse_size
from app.indexers.nyaa import parse_nyaa_rss
from app.indexers.torznab import parse_torznab
from app.library.parser import parse_release_name, sanitize_filename
from app.library.renamer import destination_path, render_filename, series_folder_name
from app.library.subtitles import detect_language_suffix

FIXTURES = Path(__file__).parent / "fixtures"


def test_parse_nyaa_style_release():
    parsed = parse_release_name("[SubsPlease] Sousou no Frieren - 01 (1080p) [ABCD1234].mkv")
    assert parsed.release_group == "SubsPlease"
    assert parsed.episode == 1
    assert parsed.resolution == "1080p"
    assert parsed.anime_title
    assert "Frieren" in parsed.anime_title


def test_parse_sxe_and_batch_and_special():
    sxe = parse_release_name("Show.Name.S02E07.720p.WEB.mkv")
    assert sxe.season == 2
    assert sxe.episode == 7
    assert sxe.resolution == "720p"

    batch = parse_release_name("[Group] Anime Title 01-12 [1080p] Batch")
    assert batch.is_batch
    assert batch.episode == 1
    assert batch.episode_end == 12

    special = parse_release_name("[Group] Anime Title OVA [1080p].mkv")
    assert special.is_special


def test_audio_and_resolution_filters_from_title():
    esp = parse_release_name("[Fansub] Titulo - 05 [1080p][Spanish]")
    assert esp.audio_subs == "ESP"
    multi = parse_release_name("Title S01E01 2160p Multi Audio")
    assert multi.resolution == "2160p"
    assert multi.audio_subs == "Multi"


def test_sanitize_invalid_characters():
    assert sanitize_filename('Frieren: Beyond/Journey?') == "Frieren BeyondJourney"
    assert "/" not in sanitize_filename("a/b\\c:d")


def test_rename_template_and_folder():
    folder = series_folder_name("Frieren", 2023, "tvdb", tvdb_id=1234)
    assert folder == "Frieren (2023) [tvdbid-1234]"
    name = render_filename(
        "{Titulo} - S{temp:02d}E{ep:02d} [{calidad}].{ext}",
        title="Frieren",
        season=1,
        episode=1,
        quality="1080p",
        ext="mkv",
    )
    assert name == "Frieren - S01E01 [1080p].mkv"
    parsed = parse_release_name("[SubsPlease] Frieren - 01 [1080p].mkv")
    dest = destination_path(
        Path("/data/media/anime"),
        official_title="Frieren",
        year=2023,
        parsed=parsed,
        source_path=Path("file.mkv"),
        template="{Titulo} - S{temp:02d}E{ep:02d} [{calidad}].{ext}",
    )
    assert str(dest) == "/data/media/anime/Frieren (2023)/Season 01/Frieren - S01E01 [1080p].mkv"


def test_subtitle_language_suffix():
    assert detect_language_suffix("episode.es.ass") == "es"
    assert detect_language_suffix("episode.eng.srt") == "en"


def test_parse_nyaa_rss_fixture():
    xml = (FIXTURES / "nyaa.xml").read_text(encoding="utf-8")
    results = parse_nyaa_rss(xml)
    assert len(results) == 2
    assert results[0].info_hash == "0123456789abcdef0123456789abcdef01234567"
    assert results[0].seeders == 120
    assert results[0].size_bytes == parse_size("1.4 GiB")
    assert results[1].resolution is None  # se rellena al enriquecer
    from app.indexers.normalize import enrich_release

    enriched = enrich_release(results[1])
    assert enriched.resolution == "720p"


def test_parse_animetosho_and_torznab_fixtures():
    payload = (FIXTURES / "animetosho.json").read_text(encoding="utf-8")
    tosho = parse_animetosho_json(payload)
    assert len(tosho) == 1
    assert tosho[0].info_hash == "83ec99f67fd274000e1eb1dc31f988f607659406"
    assert tosho[0].magnet_uri.startswith("magnet:")

    xml = (FIXTURES / "torznab.xml").read_text(encoding="utf-8")
    items = parse_torznab(xml)
    assert len(items) == 1
    assert items[0].seeders == 15
    assert items[0].info_hash == "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
