"""FastAPI REST, Binary WebSocket VPN Relay, UI WebSocket, Local Stream Proxy, and LAN Mobile Deck."""

from __future__ import annotations

from contextlib import asynccontextmanager
import os
import secrets
import subprocess
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from core.config import PORT, UI_DIST_DIR, get_or_create_lan_token
from core.engine.link_grabber import grab_and_probe_links, parse_curl_command
from core.engine.manager import DownloadManager
from core.engine.media_studio import probe_media_tracks
from core.engine.remote_zip import extract_remote_zip_entries, inspect_remote_zip
from core.engine.stream_proxy import serve_stream_range
from core.engine.video_slicer import inspect_sliceable_source
from core.lan_deck import build_mobile_deck_html, detect_lan_ip, render_qr_svg
from core.models import (
    CurlParseRequest,
    DownloadCreateRequest,
    LinkGrabRequest,
    ProxySyncPayload,
    RadarItem,
    RemoteZipExtractRequest,
    RoutingRule,
    SettingsPayload,
    TorrentAddRequest,
    VideoSliceRequest,
)


def create_app(manager: DownloadManager | None = None) -> FastAPI:
    mgr = manager or DownloadManager()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await mgr.start()
        try:
            yield
        finally:
            await mgr.shutdown()

    app = FastAPI(title="Kestrel Download Engine", version="1.0.0", lifespan=lifespan)

    _LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}
    _TRUSTED_ORIGIN_PREFIXES = (
        "http://127.0.0.1",
        "http://localhost",
        "http://testserver",
        "chrome-extension://",
        "moz-extension://",
    )

    @app.middleware("http")
    async def security_origin_and_lan_guard(request: Request, call_next: Any) -> Any:
        path = request.url.path
        client_host = (request.client.host if request.client else "") or ""
        is_loopback = client_host in _LOOPBACK_HOSTS
        is_mobile_route = (
            path == "/mobile"
            or path in ("/api/mobile/push", "/api/mobile/state")
            or path.startswith("/api/mobile/pull/")
        )
        if not is_loopback and not is_mobile_route:
            return JSONResponse({"detail": "LAN access restricted to paired Mobile Deck"}, status_code=403)
        origin = request.headers.get("origin")
        if origin and not is_mobile_route and not origin.startswith(_TRUSTED_ORIGIN_PREFIXES):
            return JSONResponse({"detail": "Cross-site origin rejected"}, status_code=403)
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            f"http://127.0.0.1:{PORT}",
            f"http://localhost:{PORT}",
            "http://127.0.0.1:17920",
            "http://localhost:17920",
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ],
        allow_origin_regex=r"^(chrome|moz)-extension://[a-z0-9-]+$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )
    app.state.manager = mgr

    # --- Health & Snapshot ---
    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "app": "Kestrel",
            "version": "1.0.0",
            "tunnel": mgr.tunnel.current_environment_summary(),
        }

    @app.get("/api/state")
    async def get_state() -> dict[str, Any]:
        return mgr.get_snapshot()

    # --- Downloads CRUD & Controls ---
    @app.post("/api/downloads")
    async def create_download(req: DownloadCreateRequest) -> dict[str, Any]:
        rec = await mgr.create_download(req)
        return rec.model_dump()

    @app.post("/api/downloads/{download_id}/pause")
    async def pause_download(download_id: str) -> dict[str, Any]:
        if download_id not in mgr.records:
            raise HTTPException(status_code=404, detail="Download not found")
        rec = await mgr.pause_download(download_id)
        return rec.model_dump()

    @app.post("/api/downloads/{download_id}/resume")
    async def resume_download(download_id: str, bypass_quarantine: bool = False) -> dict[str, Any]:
        if download_id not in mgr.records:
            raise HTTPException(status_code=404, detail="Download not found")
        rec = await mgr.resume_download(download_id, bypass_quarantine=bypass_quarantine)
        return rec.model_dump()

    @app.post("/api/downloads/{download_id}/refresh-url")
    async def refresh_download_url(download_id: str, payload: dict[str, str] | None = None) -> dict[str, Any]:
        if download_id not in mgr.records:
            raise HTTPException(status_code=404, detail="Download not found")
        new_url = (payload or {}).get("new_url")
        rec = await mgr.refresh_download_url(download_id, new_url=new_url)
        return rec.model_dump()

    @app.post("/api/downloads/{download_id}/stop-dvr")
    async def stop_dvr(download_id: str) -> dict[str, Any]:
        if download_id not in mgr.records:
            raise HTTPException(status_code=404, detail="Download not found")
        rec = await mgr.stop_live_dvr(download_id)
        return rec.model_dump()

    @app.delete("/api/downloads/completed")
    async def clear_completed_downloads(delete_files: bool = False) -> dict[str, Any]:
        cleared = await mgr.clear_completed_downloads(delete_files=delete_files)
        return {"status": "cleared", "count": len(cleared), "ids": cleared}

    @app.delete("/api/downloads/{download_id}")
    async def delete_download(download_id: str, delete_file: bool = False) -> dict[str, str]:
        await mgr.delete_download(download_id, delete_file=delete_file)
        return {"status": "deleted"}

    @app.post("/api/downloads/{download_id}/virustotal")
    async def virustotal_check(download_id: str) -> dict[str, Any]:
        if download_id not in mgr.records:
            raise HTTPException(status_code=404, detail="Download not found")
        rec = await mgr.verify_virustotal(download_id)
        return rec.model_dump()

    @app.post("/api/downloads/{download_id}/convert")
    async def convert_media(download_id: str, mode: str = Query(...)) -> dict[str, Any]:
        if download_id not in mgr.records:
            raise HTTPException(status_code=404, detail="Download not found")
        rec = await mgr.convert_download_media(download_id, mode)
        return rec.model_dump()

    @app.post("/api/downloads/{download_id}/open-folder")
    async def open_folder(download_id: str) -> dict[str, str]:
        rec = mgr.records.get(download_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Download not found")
        fpath = Path(rec.file_path)
        if os.name == "nt":
            if fpath.exists():
                subprocess.Popen(["explorer", "/select,", str(fpath)])
            elif Path(rec.save_dir).exists():
                subprocess.Popen(["explorer", str(rec.save_dir)])
        return {"status": "opened"}

    # --- Instant Stream-While-Downloading HTTP 206 Proxy ---
    @app.get("/api/stream/{download_id}")
    async def stream_download(download_id: str, request: Request) -> Any:
        rec = mgr.records.get(download_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Download not found")
        task = mgr.active_tasks.get(download_id)

        def _is_ready(pos: int) -> bool:
            if rec.status.value == "completed":
                return True
            if rec.segments:
                return any(s.start <= pos < s.start + s.downloaded for s in rec.segments)
            return pos < rec.downloaded_bytes

        return await serve_stream_range(
            request,
            Path(rec.file_path),
            rec.total_bytes,
            is_completed=(rec.status.value == "completed"),
            on_seek_offset=task.bump_byte_priority if task else None,
            is_offset_ready=_is_ready,
        )

    # --- Media Probe (yt-dlp + Track Matrix + SponsorBlock) ---
    @app.post("/api/media/probe")
    async def media_probe(payload: dict[str, Any]) -> dict[str, Any]:
        url = str(payload.get("url", "")).strip()
        if not url:
            raise HTTPException(status_code=400, detail="Missing url")
        headers = payload.get("headers") or {}
        proxy = await mgr.tunnel.resolve_proxy_url(url)
        res = await probe_media_tracks(url, headers=headers, proxy=proxy)
        return res.model_dump()

    # --- Remote ZIP X-Ray ---
    @app.post("/api/xray/zip/inspect")
    async def xray_zip_inspect(payload: dict[str, Any]) -> dict[str, Any]:
        url = str(payload.get("url", "")).strip()
        if not url:
            raise HTTPException(status_code=400, detail="Missing url")
        res = await inspect_remote_zip(url, mgr.tunnel, headers=payload.get("headers") or {})
        return res.model_dump()

    @app.post("/api/xray/zip/extract")
    async def xray_zip_extract(req: RemoteZipExtractRequest) -> dict[str, Any]:
        dest = Path(req.save_dir or mgr.db.get_setting("default_save_dir")) / "XRay_Extracted"
        res = await extract_remote_zip_entries(
            req.url,
            req.selected_paths,
            dest,
            mgr.tunnel,
            mgr.db,
            headers=req.headers,
            preferred_tier=req.preferred_tier,
        )
        await mgr.broadcast_ui({"type": "SAVINGS_UPDATE", "savings": mgr.db.get_savings_summary()})
        return res

    # --- Zero-Download Video Slicer ---
    @app.post("/api/slicer/inspect")
    async def slicer_inspect(payload: dict[str, Any]) -> dict[str, Any]:
        url = str(payload.get("url", "")).strip()
        if not url:
            raise HTTPException(status_code=400, detail="Missing url")
        return await inspect_sliceable_source(url, mgr.tunnel, headers=payload.get("headers") or {})

    @app.post("/api/slicer/cut")
    async def slicer_cut(req: VideoSliceRequest) -> dict[str, Any]:
        dl_req = DownloadCreateRequest(
            url=req.url,
            filename=req.filename,
            save_dir=req.save_dir,
            headers=req.headers,
            slice_start=req.start_sec,
            slice_end=req.end_sec,
            preferred_tier=req.preferred_tier,
            source_kind="video_slice",
        )
        rec = await mgr.start_video_slice_job(dl_req)
        return rec.model_dump()

    # --- LinkGrabber, cURL/HAR Parser & Batch Queue ---
    @app.post("/api/grabber/probe")
    async def grabber_probe(req: LinkGrabRequest) -> dict[str, Any]:
        items = await grab_and_probe_links(req.raw_input, mgr.tunnel, probe_online=req.probe_online)
        return {"items": items}

    @app.post("/api/grabber/parse-curl")
    async def grabber_parse_curl(req: CurlParseRequest) -> dict[str, Any]:
        return parse_curl_command(req.curl_text)

    # --- BitTorrent / Magnet ---
    @app.post("/api/torrents")
    async def add_torrent(req: TorrentAddRequest) -> dict[str, Any]:
        return await mgr.add_torrent(req)

    @app.post("/api/torrents/{info_hash}/stop")
    async def stop_torrent(info_hash: str) -> dict[str, str]:
        t = mgr.torrents.get(info_hash)
        if not t:
            raise HTTPException(status_code=404, detail="Torrent not found")
        t.stop()
        return {"status": "paused"}

    @app.post("/api/torrents/{info_hash}/resume")
    async def resume_torrent(info_hash: str) -> dict[str, str]:
        if info_hash not in mgr.torrents:
            raise HTTPException(status_code=404, detail="Torrent not found")
        await mgr.resume_torrent(info_hash)
        return {"status": "downloading"}

    # --- Browser Extension Integration: Proxy Sync & Media Radar ---
    @app.post("/api/extension/proxy-sync")
    async def sync_extension_proxy(payload: ProxySyncPayload) -> dict[str, Any]:
        mgr.tunnel.update_proxy_state(payload)
        await mgr.broadcast_ui({"type": "TUNNEL_UPDATE", "tunnel": mgr.tunnel.current_environment_summary()})
        return {"status": "synced", "tunnel": mgr.tunnel.current_environment_summary()}

    @app.post("/api/radar/items")
    async def add_radar_item(item: RadarItem) -> dict[str, str]:
        await mgr.record_radar_item(item)
        return {"status": "recorded"}

    @app.get("/api/radar/items")
    async def list_radar_items() -> dict[str, Any]:
        return {"items": mgr.db.list_radar_items()}

    @app.delete("/api/radar/items")
    async def clear_radar_items() -> dict[str, str]:
        mgr.db.clear_radar_items()
        return {"status": "cleared"}

    # --- Rules, Passwords, Domain Profiles, Extractors, Telemetry & Settings ---
    @app.get("/api/rules")
    async def get_rules() -> dict[str, Any]:
        return {
            "rules": mgr.db.list_routing_rules(),
            "passwords": mgr.db.list_passwords_masked(),
            "domain_profiles": mgr.db.list_domain_profiles(),
            "plugins": mgr.extractors.list_plugins(),
        }

    @app.post("/api/rules")
    async def save_rule(rule: RoutingRule) -> dict[str, Any]:
        d = rule.model_dump()
        d["enabled"] = 1 if rule.enabled else 0
        # Normalize relative target_subdir strictly without path traversal
        clean_parts = [p for p in str(d.get("target_subdir", "")).replace("\\", "/").split("/") if p and p not in (".", "..")]
        d["target_subdir"] = "/".join(p.replace(":", "_") for p in clean_parts) or "Downloads"
        if not d["id"]:
            d["id"] = f"rule-{uuid.uuid4().hex[:8]}"
        mgr.db.upsert_routing_rule(d)
        return {"rules": mgr.db.list_routing_rules()}

    @app.delete("/api/rules/{rule_id}")
    async def delete_rule(rule_id: str) -> dict[str, str]:
        mgr.db.delete_routing_rule(rule_id)
        return {"status": "deleted"}

    @app.post("/api/passwords")
    async def add_password(payload: dict[str, str]) -> dict[str, Any]:
        pwd = payload.get("password", "")
        if not pwd:
            raise HTTPException(status_code=400, detail="Empty password")
        mgr.db.add_password(pwd, payload.get("label", ""))
        return {"passwords": mgr.db.list_passwords_masked()}

    @app.delete("/api/passwords/{pid}")
    async def del_password(pid: str) -> dict[str, str]:
        mgr.db.delete_password(pid)
        return {"status": "deleted"}

    @app.post("/api/plugins/reload")
    async def reload_plugins() -> dict[str, Any]:
        mgr.extractors.reload_all()
        return {"plugins": mgr.extractors.list_plugins()}

    @app.get("/api/telemetry")
    async def telemetry() -> dict[str, Any]:
        return {
            "samples": mgr.db.get_telemetry_samples(),
            "savings": mgr.db.get_savings_summary(),
            "tunnel": mgr.tunnel.current_environment_summary(),
        }

    @app.post("/api/settings")
    async def update_settings(payload: SettingsPayload) -> dict[str, str]:
        updated = mgr.update_settings(payload)
        await mgr.broadcast_ui({"type": "SETTINGS_UPDATE", "settings": mgr.get_sanitized_settings()})
        return mgr.get_sanitized_settings()

    # --- LAN QR Mobile Deck ---
    @app.get("/api/mobile/qr")
    async def get_mobile_qr(rotate: bool = False) -> dict[str, Any]:
        if rotate:
            mgr.lan_token = get_or_create_lan_token(rotate=True)
        lan_ip = detect_lan_ip()
        mobile_url = f"http://{lan_ip}:{PORT}/mobile?token={mgr.lan_token}"
        svg = render_qr_svg(mobile_url)
        return {"url": mobile_url, "token": mgr.lan_token, "lan_ip": lan_ip, "svg": svg}

    def _verify_mobile_token(token: str) -> None:
        if not secrets.compare_digest(token or "", mgr.lan_token or ""):
            raise HTTPException(status_code=403, detail="Invalid LAN pairing token")

    @app.get("/mobile", response_class=HTMLResponse)
    async def mobile_deck(token: str = Query(...)) -> HTMLResponse:
        _verify_mobile_token(token)
        return HTMLResponse(build_mobile_deck_html(token))

    @app.post("/api/mobile/push")
    async def mobile_push(payload: dict[str, str], token: str = Query(...)) -> dict[str, Any]:
        _verify_mobile_token(token)
        url = (payload.get("url") or "").strip()
        if not url:
            raise HTTPException(status_code=400, detail="Missing url")
        rec = await mgr.create_download(DownloadCreateRequest(url=url))
        return rec.model_dump()

    @app.get("/api/mobile/state")
    async def mobile_state(token: str = Query(...)) -> dict[str, Any]:
        _verify_mobile_token(token)
        snap = mgr.get_snapshot()
        return {"total_speed_bps": snap["total_speed_bps"], "downloads": snap["downloads"][:30]}

    @app.get("/api/mobile/pull/{download_id}")
    async def mobile_pull(download_id: str, token: str = Query(...)) -> FileResponse:
        _verify_mobile_token(token)
        rec = mgr.records.get(download_id)
        if not rec or not Path(rec.file_path).exists():
            raise HTTPException(status_code=404, detail="File not found")
        return FileResponse(rec.file_path, filename=rec.filename)

    def _ws_is_trusted(ws: WebSocket) -> bool:
        chost = (ws.client.host if ws.client else "") or ""
        if chost not in _LOOPBACK_HOSTS:
            return False
        origin = ws.headers.get("origin")
        if origin and not origin.startswith(_TRUSTED_ORIGIN_PREFIXES):
            return False
        return True

    # --- WebSockets ---
    @app.websocket("/ws/ui")
    async def ws_ui(ws: WebSocket) -> None:
        if not _ws_is_trusted(ws):
            await ws.close(code=1008)
            return
        await ws.accept()
        mgr.ui_clients.add(ws)
        try:
            await ws.send_json({"type": "INIT", "snapshot": mgr.get_snapshot()})
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            mgr.ui_clients.discard(ws)
        except Exception:
            mgr.ui_clients.discard(ws)

    @app.websocket("/ws/relay")
    async def ws_relay(ws: WebSocket) -> None:
        if not _ws_is_trusted(ws):
            await ws.close(code=1008)
            return
        await ws.accept()
        await mgr.relay.attach(ws)
        await mgr.broadcast_ui({"type": "TUNNEL_UPDATE", "tunnel": mgr.tunnel.current_environment_summary()})
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("text") is not None:
                    await mgr.relay.handle_text_message(msg["text"])
                elif msg.get("bytes") is not None:
                    await mgr.relay.handle_binary_frame(msg["bytes"])
        except WebSocketDisconnect:
            pass
        finally:
            mgr.relay.detach(ws)
            await mgr.broadcast_ui({"type": "TUNNEL_UPDATE", "tunnel": mgr.tunnel.current_environment_summary()})

    # --- Serve Built React UI ---
    if UI_DIST_DIR.exists() and (UI_DIST_DIR / "index.html").exists():
        assets_dir = UI_DIST_DIR / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str) -> Any:
            if full_path.startswith(("api/", "ws/")):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            base_resolved = UI_DIST_DIR.resolve()
            candidate = (base_resolved / full_path).resolve()
            if full_path and os.path.commonpath([str(base_resolved), str(candidate)]) == str(base_resolved) and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(base_resolved / "index.html")

    return app
