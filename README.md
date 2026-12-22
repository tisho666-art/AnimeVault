# AnimeVault

Backend de la Fase 2: búsqueda en indexers, qBittorrent, importación a la biblioteca, metadatos, refresco de Jellyfin/Plex y bot de Telegram.

La UI web y el scheduler de watchlist quedan para la Fase 3.

## Arranque local

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
export DATA_DIR=./data
uvicorn app.main:app --host 0.0.0.0 --port 8765
```

Salud: `GET /health`.

## NAS (OpenMediaVault 7)

Usar `Dockerfile` y `docker-compose.yml`. Valores de este NAS:

- `PUID=1000`, `PGID=100`, `TZ=America/Tijuana`
- `network_mode: host`
- UI prevista: `http://192.168.1.7:8765`
- Disco Cloud en `/data`, descargas `/data/downloads`, biblioteca `/data/media/anime`
- FlareSolverr `http://127.0.0.1:8191/v1`
- Jellyfin `http://127.0.0.1:8096`
- Plex `http://127.0.0.1:32400`
- qBittorrent `127.0.0.1:8080`

Dejar vacíos la contraseña de qBittorrent y los tokens de Jellyfin/Plex hasta configurarlos.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```
