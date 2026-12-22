from fastapi.testclient import TestClient

from app.main import app


def test_spanish_views_and_health():
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["phase"] == "3"

        home = client.get("/", follow_redirects=False)
        assert home.status_code in {302, 307}

        for path, needle in (
            ("/buscar", "Buscador"),
            ("/descargas", "Descargas"),
            ("/watchlist", "Watchlist"),
            ("/config", "Probar FlareSolverr"),
        ):
            response = client.get(path)
            assert response.status_code == 200, path
            assert needle in response.text
            assert "AnimeVault" in response.text

        static = client.get("/static/htmx.min.js")
        assert static.status_code == 200
        assert "htmx" in static.text.lower()
