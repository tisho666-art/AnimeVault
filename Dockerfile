# AnimeVault — imagen de ejecución (Fase 3: scheduler e interfaz web).
# Base exigida: python:3.12-slim
#
# Contrato público de entorno (mismos nombres en Compose y en la UI):
#   QBIT_HOST, QBIT_PORT, QBIT_USER, QBIT_PASS, QBIT_CATEGORY
#   FLARESOLVERR_URL
#   TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, TELEGRAM_ENABLED, TELEGRAM_POLLING_ENABLED
#   JELLYFIN_URL, JELLYFIN_API_KEY, JELLYFIN_LIBRARY_ID
#   PLEX_URL, PLEX_TOKEN, PLEX_LIBRARY_SECTION_ID
#   DATABASE_URL (opcional; vacío = SQLite)
#
# En este NAS el Compose usa network_mode: host. Los valores por defecto
# de abajo apuntan a los servicios que ya escuchan en el propio host:
#   qBittorrent (publicado por Gluetun) 127.0.0.1:8080
#   FlareSolverr (network_mode host)    127.0.0.1:8191/v1
#   Jellyfin                            127.0.0.1:8096
#   Plex (network_mode host)            127.0.0.1:32400
#
# PUID, PGID y TZ se aplican en el arranque, no al construir la imagen.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    APP_HOME=/app \
    DATA_DIR=/app/data \
    MEDIA_ROOT=/data \
    DOWNLOADS_DIR=/data/downloads \
    LIBRARY_DIR=/data/media/anime \
    ANIMEVAULT_PORT=8765 \
    PUID=1000 \
    PGID=100 \
    TZ=America/Tijuana \
    UMASK=002 \
    QBIT_HOST=127.0.0.1 \
    QBIT_PORT=8080 \
    QBIT_USER="" \
    QBIT_PASS="" \
    QBIT_CATEGORY="" \
    FLARESOLVERR_URL=http://127.0.0.1:8191/v1 \
    TELEGRAM_BOT_TOKEN="" \
    TELEGRAM_CHAT_ID="" \
    TELEGRAM_ENABLED=false \
    TELEGRAM_POLLING_ENABLED=false \
    JELLYFIN_URL=http://127.0.0.1:8096 \
    JELLYFIN_API_KEY="" \
    JELLYFIN_LIBRARY_ID="" \
    PLEX_URL=http://127.0.0.1:32400 \
    PLEX_TOKEN="" \
    PLEX_LIBRARY_SECTION_ID="" \
    DATABASE_URL=""

# gosu: bajar privilegios al PUID/PGID.
# tzdata: respetar TZ.
# passwd: groupadd/useradd para crear el usuario de ejecución.
# La UI no compila Tailwind: se sirve por CDN o como archivo estático vendorizado.
# DOWNLOADS_DIR=/data/downloads y LIBRARY_DIR=/data/media/anime están confirmados:
# en el host son Cloud/downloads y Cloud/media/anime. La imagen no crea esas
# carpetas en el volumen; tienen que existir en el disco Cloud.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        gosu \
        tzdata \
        passwd \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /app/data/covers /app/data/banners /app/data/logs

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app /app/app

# El entrypoint vive en la imagen. Ajusta UID/GID, zona horaria y permisos
# de /app/data. No hace chown recursivo de /data: ese volumen es el disco Cloud
# y lo comparte qBittorrent; el proceso debe coincidir con su PUID/PGID.
RUN cat > /entrypoint.sh << 'EOF'
#!/bin/sh
set -eu

PUID="${PUID:-1000}"
PGID="${PGID:-100}"
TZ="${TZ:-America/Tijuana}"
UMASK="${UMASK:-002}"
DATA_DIR="${DATA_DIR:-/app/data}"

umask "$UMASK"

if [ -f "/usr/share/zoneinfo/${TZ}" ]; then
  ln -snf "/usr/share/zoneinfo/${TZ}" /etc/localtime
  echo "$TZ" > /etc/timezone
else
  echo "AnimeVault: TZ '${TZ}' no existe en tzdata; se deja la zona de la imagen." >&2
fi

if ! getent group "$PGID" >/dev/null 2>&1; then
  groupadd -g "$PGID" animevault
fi
GROUP_NAME="$(getent group "$PGID" | cut -d: -f1)"

if ! getent passwd "$PUID" >/dev/null 2>&1; then
  useradd -u "$PUID" -g "$PGID" -d /app -M -s /usr/sbin/nologin animevault
fi
USER_NAME="$(getent passwd "$PUID" | cut -d: -f1)"

mkdir -p "${DATA_DIR}/covers" "${DATA_DIR}/banners" "${DATA_DIR}/logs"
chown -R "${PUID}:${PGID}" "$DATA_DIR"

if [ ! -d /data ]; then
  echo "AnimeVault: falta el montaje /data del disco Cloud." >&2
  echo "Las descargas y la biblioteca de anime tienen que vivir en ese mismo volumen." >&2
fi

exec gosu "${USER_NAME}:${GROUP_NAME}" "$@"
EOF
RUN chmod 755 /entrypoint.sh

# Con network_mode: host, EXPOSE es informativo. La UI escucha en el puerto del NAS.
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/health', timeout=3)"

ENTRYPOINT ["/entrypoint.sh"]

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8765"]
