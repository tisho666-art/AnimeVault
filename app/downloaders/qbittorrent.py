"""Cliente de la WebUI API de qBittorrent."""

from __future__ import annotations

from typing import Any

import aiohttp

from app.services.settings import SettingsService


class QBittorrentError(Exception):
    pass


class QBittorrentClient:
    def __init__(self, http: aiohttp.ClientSession, settings: SettingsService) -> None:
        self.http = http
        self.settings = settings
        self._logged_in = False

    @property
    def base_url(self) -> str:
        host = self.settings.get("qbit_host") or "127.0.0.1"
        port = self.settings.get("qbit_port") or "8080"
        return f"http://{host}:{port}"

    def _headers(self) -> dict[str, str]:
        return {"Referer": self.base_url, "Origin": self.base_url}

    async def login(self) -> None:
        user = self.settings.get("qbit_user")
        password = self.settings.get("qbit_pass")
        if not user and not password:
            # Algunas instalaciones permiten WebUI local sin autenticación.
            self._logged_in = True
            return
        url = f"{self.base_url}/api/v2/auth/login"
        data = {"username": user, "password": password}
        try:
            async with self.http.post(
                url,
                data=data,
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                body = (await resp.text()).strip()
                if resp.status in {401, 403} or body.lower() == "fails.":
                    raise QBittorrentError("Login de qBittorrent rechazado")
                if resp.status >= 400:
                    raise QBittorrentError(f"Login qBittorrent HTTP {resp.status}")
        except aiohttp.ClientError as exc:
            raise QBittorrentError(f"No se pudo conectar a qBittorrent: {exc}") from exc
        self._logged_in = True

    async def _request(
        self,
        method: str,
        path: str,
        *,
        data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        retry_login: bool = True,
    ) -> aiohttp.ClientResponse:
        if not self._logged_in:
            await self.login()
        url = f"{self.base_url}{path}"
        try:
            resp = await self.http.request(
                method,
                url,
                data=data,
                params=params,
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=30),
            )
        except aiohttp.ClientError as exc:
            raise QBittorrentError(f"Error de red con qBittorrent: {exc}") from exc
        if resp.status in {401, 403} and retry_login:
            resp.release()
            self._logged_in = False
            await self.login()
            return await self._request(method, path, data=data, params=params, retry_login=False)
        return resp

    async def test_connection(self) -> dict[str, Any]:
        await self.login()
        resp = await self._request("GET", "/api/v2/app/version")
        try:
            if resp.status >= 400:
                raise QBittorrentError(f"qBittorrent HTTP {resp.status}")
            version = (await resp.text()).strip()
        finally:
            resp.release()
        api_resp = await self._request("GET", "/api/v2/app/webapiVersion")
        try:
            api_version = (await api_resp.text()).strip() if api_resp.status < 400 else ""
        finally:
            api_resp.release()
        return {"ok": True, "version": version, "webapi_version": api_version, "url": self.base_url}

    async def add_torrent(
        self,
        *,
        magnet_uri: str | None = None,
        torrent_url: str | None = None,
        torrent_bytes: bytes | None = None,
        category: str | None = None,
        save_path: str | None = None,
    ) -> None:
        form = aiohttp.FormData()
        urls = magnet_uri or torrent_url
        if torrent_bytes:
            form.add_field(
                "torrents",
                torrent_bytes,
                filename="download.torrent",
                content_type="application/x-bittorrent",
            )
        elif urls:
            form.add_field("urls", urls)
        else:
            raise QBittorrentError("Hace falta un magnet o un .torrent")
        category = category if category is not None else self.settings.get("qbit_category")
        save_path = save_path or self.settings.get("qbit_save_path") or self.settings.get("downloads_dir")
        if category:
            form.add_field("category", category)
        if save_path:
            form.add_field("savepath", save_path)
            form.add_field("autoTMM", "false")
        if not self._logged_in:
            await self.login()
        try:
            async with self.http.post(
                f"{self.base_url}/api/v2/torrents/add",
                data=form,
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                body = (await resp.text()).strip()
                if resp.status >= 400 or body.lower() == "fails.":
                    raise QBittorrentError(f"No se pudo añadir el torrent: {body or resp.status}")
        except aiohttp.ClientError as exc:
            raise QBittorrentError(f"Error al añadir torrent: {exc}") from exc

    async def list_torrents(self, category: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        category = category if category is not None else self.settings.get("qbit_category")
        if category:
            params["category"] = category
        resp = await self._request("GET", "/api/v2/torrents/info", params=params or None)
        try:
            if resp.status >= 400:
                raise QBittorrentError(f"No se pudo listar torrents: HTTP {resp.status}")
            payload = await resp.json(content_type=None)
        finally:
            resp.release()
        results = []
        for item in payload or []:
            results.append(
                {
                    "hash": item.get("hash"),
                    "name": item.get("name"),
                    "state": item.get("state"),
                    "progress": item.get("progress"),
                    "dlspeed": item.get("dlspeed"),
                    "eta": item.get("eta"),
                    "category": item.get("category"),
                    "save_path": item.get("save_path"),
                    "content_path": item.get("content_path"),
                    "size": item.get("size"),
                    "magnet_uri": item.get("magnet_uri"),
                }
            )
        return results

    async def _pause_or_resume(self, action_v5: str, action_legacy: str, hashes: str) -> None:
        resp = await self._request("POST", f"/api/v2/torrents/{action_v5}", data={"hashes": hashes})
        try:
            if resp.status == 404:
                resp.release()
                resp = await self._request("POST", f"/api/v2/torrents/{action_legacy}", data={"hashes": hashes})
            if resp.status >= 400:
                raise QBittorrentError(f"qBittorrent HTTP {resp.status} en {action_v5}")
        finally:
            if not resp.closed:
                resp.release()

    async def pause(self, hashes: str) -> None:
        await self._pause_or_resume("stop", "pause", hashes)

    async def resume(self, hashes: str) -> None:
        await self._pause_or_resume("start", "resume", hashes)

    async def delete(self, hashes: str, delete_files: bool = False) -> None:
        resp = await self._request(
            "POST",
            "/api/v2/torrents/delete",
            data={"hashes": hashes, "deleteFiles": "true" if delete_files else "false"},
        )
        try:
            if resp.status >= 400:
                raise QBittorrentError(f"No se pudo eliminar: HTTP {resp.status}")
        finally:
            resp.release()
