"""Bot de Telegram v20+ dentro del lifespan de FastAPI."""

from __future__ import annotations

import html
import logging
from typing import Any

import aiohttp
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from app.db.models import DownloadJob, LibraryItem, Release, TelegramNotificationSettings
from app.db.session import session_scope
from app.indexers.types import SearchQuery
from app.indexers.http import HttpClient
from app.indexers.search import search_indexers
from app.media_servers.debounce import LibraryRefreshService
from app.services.downloads import DownloadService
from app.services.logs import write_module_log
from app.services.settings import SettingsService
from app.services.status import collect_status
from app.timeutil import utcnow_iso

logger = logging.getLogger("animevault.telegram")


def sanitize_html(text: str) -> str:
    return html.escape(text or "", quote=False)


def authorized_chat_ids(settings: SettingsService) -> set[int]:
    ids: set[int] = set()
    for raw in settings.authorized_chat_ids():
        try:
            ids.add(int(raw))
        except ValueError:
            continue
    return ids


class TelegramService:
    def __init__(self) -> None:
        self.application: Application | None = None
        self.http: aiohttp.ClientSession | None = None
        self.refresh: LibraryRefreshService | None = None
        self.polling = False

    def bind(self, http: aiohttp.ClientSession, refresh: LibraryRefreshService) -> None:
        self.http = http
        self.refresh = refresh

    def _session_settings(self):
        session = session_scope()
        return session, SettingsService(session)

    async def _guard(self, update: Update) -> bool:
        chat = update.effective_chat
        if chat is None:
            return False
        session, settings = self._session_settings()
        try:
            allowed = authorized_chat_ids(settings)
            if chat.id not in allowed:
                write_module_log(
                    session,
                    "telegram",
                    f"Chat no autorizado ignorado: {chat.id}",
                    "warning",
                )
                session.commit()
                return False
            return True
        finally:
            session.close()

    async def start(self, http: aiohttp.ClientSession, refresh: LibraryRefreshService) -> None:
        self.bind(http, refresh)
        session, settings = self._session_settings()
        try:
            enabled = settings.get_bool("telegram_enabled")
            polling = settings.get_bool("telegram_polling_enabled")
            token = settings.get("telegram_bot_token").strip()
        finally:
            session.close()
        if not enabled or not token:
            logger.info("Telegram deshabilitado o sin token; no se inicia el bot.")
            return
        application = Application.builder().token(token).build()
        application.add_handler(CommandHandler("start", self.cmd_start))
        application.add_handler(CommandHandler("buscar", self.cmd_buscar))
        application.add_handler(CommandHandler("descargas", self.cmd_descargas))
        application.add_handler(CommandHandler("watchlist", self.cmd_watchlist))
        application.add_handler(CommandHandler("escanear", self.cmd_escanear))
        application.add_handler(CommandHandler("estado", self.cmd_estado))
        application.add_handler(CallbackQueryHandler(self.on_callback))
        await application.initialize()
        await application.start()
        self.application = application
        if polling:
            if application.updater is None:
                raise RuntimeError("El bot de Telegram no tiene updater")
            await application.updater.start_polling(drop_pending_updates=True)
            self.polling = True
            logger.info("Polling de Telegram iniciado.")
        else:
            logger.info("Telegram iniciado sin polling (TELEGRAM_POLLING_ENABLED=false).")

    async def stop(self) -> None:
        application = self.application
        if application is None:
            return
        try:
            if self.polling and application.updater is not None:
                await application.updater.stop()
            await application.stop()
            await application.shutdown()
        finally:
            self.application = None
            self.polling = False

    async def send_test_message(self) -> dict[str, Any]:
        session, settings = self._session_settings()
        try:
            token = settings.get("telegram_bot_token").strip()
            chats = authorized_chat_ids(settings)
            parse_mode = settings.get("telegram_parse_mode") or "HTML"
        finally:
            session.close()
        if not token:
            return {"ok": False, "error": "TELEGRAM_BOT_TOKEN vacío"}
        if not chats:
            return {"ok": False, "error": "TELEGRAM_CHAT_ID vacío"}
        from telegram import Bot

        bot = self.application.bot if self.application is not None else Bot(token)
        sent = []
        text = sanitize_html("AnimeVault: mensaje de prueba.")
        kwargs: dict[str, Any] = {}
        if parse_mode.upper() == "HTML":
            kwargs["parse_mode"] = ParseMode.HTML
        for chat_id in chats:
            await bot.send_message(chat_id=chat_id, text=text, **kwargs)
            sent.append(chat_id)
        return {"ok": True, "chats": sent}

    async def notify(self, kind: str, text: str) -> None:
        session, settings = self._session_settings()
        try:
            if not settings.get_bool("telegram_enabled"):
                return
            row = session.get(TelegramNotificationSettings, 1)
            if row is None:
                return
            flags = {
                "episode_sent": row.notify_episode_sent,
                "download_imported": row.notify_download_imported,
                "critical_error": row.notify_critical_errors,
            }
            if not flags.get(kind, 0):
                return
            chats = authorized_chat_ids(settings)
        finally:
            session.close()
        if self.application is None or not chats:
            return
        safe = sanitize_html(text)
        for chat_id in chats:
            await self.application.bot.send_message(
                chat_id=chat_id,
                text=safe,
                parse_mode=ParseMode.HTML,
            )

    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update) or update.message is None:
            return
        await update.message.reply_text(
            "AnimeVault. Comandos: /buscar /descargas /watchlist /escanear /estado"
        )

    async def cmd_buscar(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update) or update.message is None:
            return
        query_text = " ".join(context.args or []).strip()
        if not query_text:
            await update.message.reply_text("Uso: /buscar <título>")
            return
        session, settings = self._session_settings()
        try:
            assert self.http is not None
            http = HttpClient(self.http, session, settings)
            payload = await search_indexers(session, http, SearchQuery(title=query_text))
            session.commit()
        except Exception as exc:
            session.rollback()
            await update.message.reply_text(f"Error de búsqueda: {sanitize_html(str(exc))}", parse_mode=ParseMode.HTML)
            return
        finally:
            session.close()
        results = payload.get("results") or []
        if not results:
            extra = ""
            if payload.get("errors"):
                extra = " Algunos indexers fallaron."
            await update.message.reply_text("Sin resultados." + extra)
            return
        lines = [f"<b>Resultados:</b> {sanitize_html(query_text)}"]
        buttons = []
        session = session_scope()
        try:
            for item in results[:8]:
                title = item.get("title") or ""
                seeders = item.get("seeders")
                lines.append(f"• {sanitize_html(title)} [{seeders or 0}S]")
                release = (
                    session.query(Release)
                    .filter(Release.guid == item.get("guid"), Release.indexer_id == item.get("indexer_id"))
                    .one_or_none()
                )
                if release is not None:
                    buttons.append(
                        [InlineKeyboardButton(f"Bajar: {title[:40]}", callback_data=f"grab:{release.id}")]
                    )
            session.commit()
        finally:
            session.close()
        markup = InlineKeyboardMarkup(buttons) if buttons else None
        await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=markup)

    async def cmd_descargas(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update) or update.message is None:
            return
        session, settings = self._session_settings()
        try:
            assert self.http is not None
            torrents = await DownloadService(session, self.http, settings).panel()
            session.commit()
        except Exception as exc:
            session.rollback()
            await update.message.reply_text(f"No se pudieron leer las descargas: {exc}")
            return
        finally:
            session.close()
        if not torrents:
            await update.message.reply_text("No hay descargas.")
            return
        lines = ["<b>Descargas</b>"]
        buttons = []
        for item in torrents[:8]:
            name = item.get("name") or item.get("hash") or "?"
            progress = float(item.get("progress") or 0) * 100
            lines.append(
                f"• {sanitize_html(str(name))} {progress:.1f}% {sanitize_html(str(item.get('state') or ''))}"
            )
            torrent_hash = item.get("hash")
            if torrent_hash:
                buttons.append(
                    [
                        InlineKeyboardButton("Pausa", callback_data=f"pause:{torrent_hash}"),
                        InlineKeyboardButton("Seguir", callback_data=f"resume:{torrent_hash}"),
                        InlineKeyboardButton("Borrar", callback_data=f"del:{torrent_hash}"),
                    ]
                )
        await update.message.reply_text(
            "\n".join(lines),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons) if buttons else None,
        )

    async def cmd_watchlist(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update) or update.message is None:
            return
        session = session_scope()
        try:
            items = session.query(LibraryItem).all()
            if not items:
                await update.message.reply_text("La watchlist está vacía.")
                return
            lines = ["<b>Watchlist</b>"]
            from app.db.models import Anime

            for item in items[:20]:
                anime = session.get(Anime, item.anime_id)
                title = anime.title_official if anime else f"#{item.anime_id}"
                flag = "monitor" if item.monitored else "pausa"
                lines.append(f"• {sanitize_html(title)} ({flag})")
            await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
        finally:
            session.close()

    async def cmd_escanear(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update) or update.message is None:
            return
        session, settings = self._session_settings()
        try:
            assert self.refresh is not None
            queued = self.refresh.request_all(session, settings, manual=True)
            session.commit()
        except Exception as exc:
            session.rollback()
            await update.message.reply_text(f"No se pudo encolar el escaneo: {exc}")
            return
        finally:
            session.close()
        keyboard = InlineKeyboardMarkup(
            [[InlineKeyboardButton("Escanear ahora", callback_data="scan")]]
        )
        await update.message.reply_text(
            "Escaneo de biblioteca encolado: " + ", ".join(row["target"] for row in queued),
            reply_markup=keyboard,
        )

    async def cmd_estado(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update) or update.message is None:
            return
        session, settings = self._session_settings()
        try:
            assert self.http is not None
            status = await collect_status(session, self.http, settings)
            session.commit()
        finally:
            session.close()
        lines = [
            "<b>Estado AnimeVault</b>",
            f"Indexers activos: {status['indexers']}",
            f"Watchlist: {status['watchlist']}",
            f"Trabajos: {status['downloads']}",
            f"qBittorrent: {'ok' if status['qbit'].get('ok') else 'error'}",
            f"Jellyfin: {'ok' if status['jellyfin'].get('ok') else 'error'}",
            f"Plex: {'ok' if status['plex'].get('ok') else 'error'}",
            f"FlareSolverr: {'ok' if status['flaresolverr'].get('ok') else 'error'}",
        ]
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Descargas", callback_data="panel:downloads"),
                    InlineKeyboardButton("Watchlist", callback_data="panel:watchlist"),
                ]
            ]
        )
        await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=keyboard)

    async def on_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None:
            return
        if not await self._guard(update):
            await query.answer("No autorizado", show_alert=True)
            return
        data = query.data or ""
        await query.answer()
        session, settings = self._session_settings()
        try:
            assert self.http is not None
            if data.startswith("grab:"):
                release_id = int(data.split(":", 1)[1])
                release = session.get(Release, release_id)
                if release is None:
                    await query.edit_message_text("Release no encontrada.")
                    return
                result = await DownloadService(session, self.http, settings).grab(
                    release_title=release.title,
                    magnet_uri=release.magnet_uri,
                    torrent_url=release.download_url,
                    info_hash=release.info_hash,
                    release_id=release.id,
                    indexer_id=release.indexer_id,
                )
                session.commit()
                await self.notify("episode_sent", f"Enviado a qBittorrent: {release.title}")
                await query.edit_message_text(f"Descarga: {result.get('status')}")
                return
            if data.startswith("pause:") or data.startswith("resume:") or data.startswith("del:"):
                action, torrent_hash = data.split(":", 1)
                service = DownloadService(session, self.http, settings)
                if action == "pause":
                    await service.qbit.pause(torrent_hash)
                elif action == "resume":
                    await service.qbit.resume(torrent_hash)
                else:
                    await service.qbit.delete(torrent_hash, delete_files=False)
                    job = (
                        session.query(DownloadJob)
                        .filter(DownloadJob.qbit_hash == torrent_hash)
                        .one_or_none()
                    )
                    if job:
                        job.status = "removed"
                        job.updated_at = utcnow_iso()
                session.commit()
                await query.edit_message_text(f"Acción {action} aplicada.")
                return
            if data == "scan":
                assert self.refresh is not None
                self.refresh.request_all(session, settings, manual=True)
                session.commit()
                await query.edit_message_text("Escaneo encolado.")
                return
            if data == "panel:downloads":
                await query.edit_message_text("Usa /descargas para el panel.")
                return
            if data == "panel:watchlist":
                await query.edit_message_text("Usa /watchlist para ver la lista.")
                return
        except Exception as exc:
            session.rollback()
            await query.edit_message_text(f"Error: {exc}")
        finally:
            session.close()


telegram_service = TelegramService()
