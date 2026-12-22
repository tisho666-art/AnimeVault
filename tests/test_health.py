from fastapi.testclient import TestClient

from app.main import app


def test_health_and_schema_bootstrap():
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "ok"
        settings = client.get("/api/settings")
        assert settings.status_code == 200
        data = settings.json()
        assert data["qbit_host"] == "127.0.0.1"
        assert data["qbit_port"] == "8080"
        assert data["flaresolverr_url"] == "http://127.0.0.1:8191/v1"
        assert data["transfer_mode"] == "hardlink"
        indexers = client.get("/api/indexers")
        assert indexers.status_code == 200
        names = {row["name"] for row in indexers.json()}
        assert "Nyaa.si" in names
        assert "AnimeTosho" in names
