from fastapi.testclient import TestClient

from app.db.models import Indexer, IndexerRequestLog, ModuleLog
from app.db.session import session_scope
from app.indexers.http import HttpClient
from app.indexers.normalize import apply_filters, enrich_release
from app.indexers.types import ReleaseResult, SearchQuery
from app.library.language import detect_audio_subs
from app.main import app
from app.scheduler.rules import SeriesRules, matches_rules
from app.scheduler.watchlist import pick_best_release
from app.services.settings import SettingsService


def test_detects_spanish_and_english_tags():
    assert detect_audio_subs("[Group] Show - 01 [1080p][LAT]") == "LAT"
    assert detect_audio_subs("Show.S01E01.Español.Latino.1080p") == "LAT"
    assert detect_audio_subs("Show - 01 [ES-LA]") == "LAT"
    assert detect_audio_subs("[Fansub] Titulo - 05 [1080p][Spanish]") == "ESP"
    assert detect_audio_subs("Show - 02 [SUB ESP]") == "ESP"
    assert detect_audio_subs("Show - 03 [Castellano]") == "ESP"
    assert detect_audio_subs("Show - 04 [ENG]") == "ENG"


def test_spanish_ranks_above_english_even_with_fewer_seeders():
    english = enrich_release(
        ReleaseResult(guid="eng", title="Show - 01 [1080p][ENG]", indexer="Nyaa", seeders=80)
    )
    latino = enrich_release(
        ReleaseResult(guid="lat", title="Show - 01 [1080p][LAT]", indexer="Nyaa", seeders=3)
    )
    castellano = enrich_release(
        ReleaseResult(guid="esp", title="Show - 01 [1080p][SUB ESP]", indexer="Nyaa", seeders=10)
    )
    ranked = apply_filters(
        [english, castellano, latino],
        SearchQuery(title="Show", sort_by="seeders", language_preference="LAT"),
    )
    assert [item.audio_subs for item in ranked] == ["LAT", "ESP", "ENG"]


def test_default_lat_rules_accept_english_but_prefer_spanish():
    rules = SeriesRules(preferred_audio_subs="LAT")
    assert matches_rules("[Group] Show - 01 (1080p) [LAT]", rules)
    assert matches_rules("[Group] Show - 01 (1080p) [ENG]", rules)
    chosen = pick_best_release(
        [
            {"title": "[Group] Show - 01 (1080p) [ENG]", "audio_subs": "ENG", "seeders": 90, "resolution": "1080p"},
            {"title": "[Group] Show - 01 (1080p) [Latino]", "audio_subs": "LAT", "seeders": 4, "resolution": "1080p"},
        ],
        rules,
    )
    assert chosen is not None
    assert chosen["audio_subs"] == "LAT"


def test_explicit_spanish_rule_still_rejects_english():
    rules = SeriesRules(preferred_audio_subs="ESP")
    assert matches_rules("[Group] Show - 01 (1080p) [ESP]", rules)
    assert not matches_rules("[Group] Show - 01 (1080p) [ENG]", rules)


def test_private_indexer_secret_is_not_written_to_logs():
    secret = "tracker-secret-ZX9-never-log"
    with TestClient(app) as client:
        created = client.post(
            "/ui/config/indexers",
            data={
                "name": "Tracker privado de prueba",
                "indexer_type": "torznab",
                "privacy": "private",
                "base_url": "https://jackett.local/api/v2.0/indexers/demo/results/torznab/api",
                "api_key": secret,
                "password": secret,
                "passkey": secret,
                "priority": "40",
            },
        )
        assert created.status_code == 200
        page = client.get("/config")
        assert page.status_code == 200
        assert secret not in page.text
        assert "Tracker privado de prueba" in page.text
        assert "********" in page.text

        session = session_scope()
        try:
            row = session.query(Indexer).filter(Indexer.name == "Tracker privado de prueba").one()
            assert row.api_key == secret
            assert row.privacy == "private"
            http = HttpClient(session=None, db=session, settings=SettingsService(session))  # type: ignore[arg-type]
            http._log(
                indexer_id=row.id,
                url=f"https://jackett.local/api?apikey={secret}&passkey={secret}",
                query="frieren",
                attempt=1,
                used_flaresolverr=False,
                status=200,
                cloudflare=False,
                duration_ms=12,
                success=True,
                error=f"fallo con apikey={secret}",
            )
            session.commit()
            logs = session.query(IndexerRequestLog).filter(IndexerRequestLog.indexer_id == row.id).all()
            module_logs = session.query(ModuleLog).all()
            blob = " ".join(
                [
                    *(item.request_url or "" for item in logs),
                    *(item.error_message or "" for item in logs),
                    *(item.message or "" for item in module_logs),
                    *(item.details_json or "" for item in module_logs),
                ]
            )
            assert secret not in blob
            assert "********" in blob
        finally:
            session.close()
