# AnimeVault

AnimeVault busca, monitoriza, descarga y organiza anime. Incluye el backend de indexers, qBittorrent, importación, metadatos, Jellyfin/Plex y Telegram, más el scheduler de watchlist y la interfaz web en español.

La UI se abre en `http://192.168.1.7:8765` (Buscador, Descargas, Watchlist, Configuración y Logs).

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

Indexers extra, incluidos semi-privados y privados, se añaden en Configuración. Las credenciales se guardan en SQLite y no se versionan. TMDB necesita `TMDB_API_KEY`. AniDB necesita un cliente registrado en `ANIDB_CLIENT`. Si faltan, la UI lo indica y se usa AniList.

El idioma por defecto es español latino (`LAT`). El inglés (`ENG`) se acepta con menor prioridad.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```
