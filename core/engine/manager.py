"""Master DownloadManager orchestrating engines, queue concurrency, Focus mode, extractors, and live WS telemetry."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import WebSocket

from core.config import DEFAULT_DOWNLOAD_DIR, ensure_directories, get_or_create_lan_token
from core.database import Database
from core.engine.focus_monitor import FocusState, probe_focus_state
from core.engine.hls_dash import LiveDvrRecorder, download_hls_segments_to_mp4, parse_mpd, resolve_hls_master_tracks
from core.engine.link_grabber import auto_extract_archive, parse_curl_command
from core.engine.media_studio import (
    DownloadCancelledError,
    convert_or_master,
    download_multitrack_media,
    fetch_sponsorblock_segments,
    sniff_embed_media_url,
)
from core.engine.routing import resolve_destination
from core.engine.security import check_virustotal_hash, compute_hashes
from core.engine.throttle import TokenBucketThrottle
from core.engine.torrent import TorrentSession
from core.engine.tunnel import AdaptiveTunnelResolver, BrowserRelayHub
from core.engine.video_slicer import slice_remote_video
from core.engine.work_stealing import WorkStealingTask, extract_filename_from_headers_or_url
from core.extractors.loader import ExtractorLoader
from core.models import (
    DownloadCreateRequest,
    DownloadRecord,
    DownloadStatus,
    RadarItem,
    SecurityReport,
    SegmentState,
    SettingsPayload,
    TorrentAddRequest,
    TunnelTier,
)

_SENSITIVE_HDR_RE = re.compile(r"(?:cookie|authorization|token|secret|auth|session|apikey|api-key)", re.I)

_YTDLP_SITE_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "instagram.com",
    "twitch.tv",
    "vimeo.com",
    "dailymotion.com",
    "bilibili.com",
    "kick.com",
    "facebook.com",
    "fb.watch",
    "rumble.com",
    "soundcloud.com",
    "reddit.com",
)


def _is_ytdlp_site_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return False
    return any(host == d or host.endswith(f".{d}") for d in _YTDLP_SITE_DOMAINS)


def _sanitize_headers(headers: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in (headers or {}).items():
        if _SENSITIVE_HDR_RE.search(str(k)):
            out[k] = f"<redacted {len(str(v))} chars>"
        else:
            out[k] = v
    return out


def _sanitize_record_dict(rec: DownloadRecord) -> dict[str, Any]:
    d = rec.model_dump()
    d["headers"] = _sanitize_headers(rec.headers)
    return d


def _row_to_record(row: dict[str, Any]) -> DownloadRecord:
    segs_raw = json.loads(row.get("segments_json") or "[]")
    sec_raw = json.loads(row.get("security_json") or "{}")
    hdrs_raw = json.loads(row.get("headers_json") or "{}")
    return DownloadRecord(
        id=row["id"],
        url=row["url"],
        final_url=row["final_url"],
        filename=row["filename"],
        save_dir=row["save_dir"],
        file_path=row["file_path"],
        status=DownloadStatus(row["status"]),
        total_bytes=int(row["total_bytes"] or 0),
        downloaded_bytes=int(row["downloaded_bytes"] or 0),
        speed_bps=0.0,
        eta_seconds=None,
        progress=(round((row["downloaded_bytes"] / row["total_bytes"]) * 100.0, 2) if row["total_bytes"] else 0.0),
        tunnel_tier=TunnelTier(row.get("tunnel_tier") or "DIRECT"),
        http_protocol=row.get("http_protocol") or "HTTP/2",
        remote_ip=row.get("remote_ip") or "",
        accept_ranges=bool(row.get("accept_ranges", 1)),
        connections=int(row.get("connections") or 8),
        source_kind=row.get("source_kind") or "direct",
        category=row.get("category") or "General",
        mime_type=row.get("mime_type") or "application/octet-stream",
        thumbnail_url=row.get("thumbnail_url"),
        page_url=row.get("page_url"),
        error_message=row.get("error_message"),
        stream_ready=row["status"] == "completed",
        segments=[SegmentState(**s) for s in segs_raw],
        workers=[],
        security=SecurityReport(**sec_raw) if sec_raw else SecurityReport(),
        headers=hdrs_raw,
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
        completed_at=row.get("completed_at"),
    )


def _record_to_db(rec: DownloadRecord) -> dict[str, Any]:
    return {
        "id": rec.id,
        "url": rec.url,
        "final_url": rec.final_url,
        "filename": rec.filename,
        "save_dir": rec.save_dir,
        "file_path": rec.file_path,
        "status": rec.status.value,
        "total_bytes": rec.total_bytes,
        "downloaded_bytes": rec.downloaded_bytes,
        "tunnel_tier": rec.tunnel_tier.value,
        "http_protocol": rec.http_protocol,
        "remote_ip": rec.remote_ip,
        "accept_ranges": 1 if rec.accept_ranges else 0,
        "connections": rec.connections,
        "source_kind": rec.source_kind,
        "category": rec.category,
        "mime_type": rec.mime_type,
        "thumbnail_url": rec.thumbnail_url,
        "page_url": rec.page_url,
        "error_message": rec.error_message,
        "headers_json": json.dumps(rec.headers),
        "meta_json": "{}",
        "segments_json": json.dumps([s.model_dump() for s in rec.segments]),
        "security_json": json.dumps(rec.security.model_dump()),
        "created_at": rec.created_at,
        "updated_at": rec.updated_at,
        "completed_at": rec.completed_at,
    }


class DownloadManager:
    """Central runtime coordinator for all Kestrel downloads, streams, torrents, tunnels, and telemetry."""

    def __init__(self, db: Database | None = None) -> None:
        ensure_directories()
        self.db = db or Database()
        self.relay = BrowserRelayHub()
        self.tunnel = AdaptiveTunnelResolver(self.db, self.relay)
        self.extractors = ExtractorLoader()
        self.global_throttle = TokenBucketThrottle(int(self.db.get_setting("global_speed_limit_bps", "0") or "0"))

        self.records: dict[str, DownloadRecord] = {}
        for row in self.db.list_downloads():
            rec = _row_to_record(row)
            if rec.status in (
                DownloadStatus.DOWNLOADING,
                DownloadStatus.PROBING,
                DownloadStatus.VERIFYING,
                DownloadStatus.MERGING,
                DownloadStatus.EXTRACTING,
                DownloadStatus.QUEUED,
            ):
                rec.status = DownloadStatus.PAUSED
            self.records[rec.id] = rec

        self.active_tasks: dict[str, WorkStealingTask] = {}
        self.active_dvr: dict[str, LiveDvrRecorder] = {}
        self.active_bg_jobs: dict[str, asyncio.Task[Any]] = {}
        self._ytdlp_cancels: dict[str, threading.Event] = {}
        self._queued_requests: list[tuple[str, DownloadCreateRequest | None]] = []
        self._deleted_ids: set[str] = set()
        self.torrents: dict[str, TorrentSession] = {}
        self._torrent_tasks: dict[str, asyncio.Task[Any]] = {}
        self.ui_clients: set[WebSocket] = set()
        self._cached_disk_free_bytes: int = 0
        try:
            sd = Path(self.db.get_setting("default_save_dir") or DEFAULT_DOWNLOAD_DIR)
            self._cached_disk_free_bytes = shutil.disk_usage(sd if sd.exists() else sd.parent).free
        except Exception:
            pass

        self.focus_state = FocusState(active=False, reason="")
        self._bg_loop_task: asyncio.Task[None] | None = None
        self._started = False
        self.lan_token = get_or_create_lan_token()

    def get_sanitized_settings(self) -> dict[str, str]:
        raw = dict(self.db.get_all_settings())
        vt = raw.get("virustotal_api_key", "")
        raw["virustotal_configured"] = "1" if vt else "0"
        raw["virustotal_api_key"] = ""
        return raw

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        self.extractors.start_watching()
        self._bg_loop_task = asyncio.create_task(self._telemetry_and_focus_loop())

    async def shutdown(self) -> None:
        self._started = False
        if self._bg_loop_task:
            self._bg_loop_task.cancel()
            try:
                await self._bg_loop_task
            except asyncio.CancelledError:
                pass
        for t in list(self.active_tasks.values()):
            t.pause()
        for d in list(self.active_dvr.values()):
            d.stop()
        for ev in list(self._ytdlp_cancels.values()):
            ev.set()
        for tor in list(self.torrents.values()):
            tor.stop()
        pending = [job for job in list(self.active_bg_jobs.values()) if not job.done()]
        if pending:
            await asyncio.wait(pending, timeout=2.5)
            for job in pending:
                if not job.done():
                    job.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        self.extractors.stop_watching()
        self.db.close()

    async def _telemetry_and_focus_loop(self) -> None:
        tick = 0
        while self._started:
            try:
                await asyncio.sleep(1.0)
                tick += 1
                focus_enabled = self.db.get_setting("focus_throttle_enabled", "1") == "1"
                user_cap = int(self.db.get_setting("global_speed_limit_bps", "0") or "0")
                if focus_enabled and tick % 3 == 0:
                    self.focus_state = await asyncio.to_thread(probe_focus_state)
                elif not focus_enabled:
                    self.focus_state = FocusState(active=False, reason="")

                if focus_enabled and self.focus_state.active:
                    focus_cap = int(self.db.get_setting("focus_throttle_bps", str(2 * 1024 * 1024)) or "0")
                    eff = min(user_cap, focus_cap) if user_cap > 0 and focus_cap > 0 else focus_cap
                    self.global_throttle.set_limit(eff)
                else:
                    self.global_throttle.set_limit(user_cap)

                total_speed = sum(r.speed_bps for r in self.records.values() if r.status == DownloadStatus.DOWNLOADING)
                active_cnt = sum(1 for r in self.records.values() if r.status == DownloadStatus.DOWNLOADING)
                tier = self.tunnel.current_environment_summary()["active_default_tier"]
                if tick % 2 == 0:
                    await asyncio.to_thread(self.db.add_telemetry_sample, total_speed, active_cnt, tier)
                if tick % 5 == 1:
                    save_dir = Path(self.db.get_setting("default_save_dir") or DEFAULT_DOWNLOAD_DIR)
                    try:
                        self._cached_disk_free_bytes = await asyncio.to_thread(
                            lambda p: shutil.disk_usage(p).free,
                            save_dir if save_dir.exists() else save_dir.parent,
                        )
                    except Exception:
                        pass

                await self.broadcast_ui({"type": "HEARTBEAT", "snapshot": self.get_snapshot()})
            except asyncio.CancelledError:
                break
            except Exception:
                pass

    async def broadcast_ui(self, payload: dict[str, Any]) -> None:
        if not self.ui_clients:
            return
        text = json.dumps(payload)
        dead: list[WebSocket] = []
        for ws in list(self.ui_clients):
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.ui_clients.discard(ws)

    def get_snapshot(self) -> dict[str, Any]:
        downloads = sorted(self.records.values(), key=lambda r: r.created_at, reverse=True)
        total_speed = sum(r.speed_bps for r in downloads if r.status == DownloadStatus.DOWNLOADING)
        active_cnt = sum(1 for r in downloads if r.status in (DownloadStatus.DOWNLOADING, DownloadStatus.PROBING, DownloadStatus.MERGING))
        return {
            "downloads": [_sanitize_record_dict(d) for d in downloads],
            "total_speed_bps": round(total_speed, 2),
            "active_count": active_cnt,
            "tunnel": self.tunnel.current_environment_summary(),
            "focus": {"active": self.focus_state.active, "reason": self.focus_state.reason},
            "global_speed_limit_bps": self.global_throttle.rate,
            "disk_free_bytes": self._cached_disk_free_bytes,
            "torrents": [t.to_dict() for t in self.torrents.values()],
            "radar_count": len(self.db.list_radar_items()),
            "savings": self.db.get_savings_summary(),
            "settings": self.get_sanitized_settings(),
        }

    async def _on_record_update(self, rec: DownloadRecord) -> None:
        if rec.id in self._deleted_ids:
            return
        self.records[rec.id] = rec
        self.db.upsert_download(_record_to_db(rec))
        await self.broadcast_ui({"type": "DOWNLOAD_UPDATE", "download": _sanitize_record_dict(rec)})

    async def create_download(self, req: DownloadCreateRequest) -> DownloadRecord:
        url = req.url.strip()
        if url.lower().startswith("curl "):
            parsed = parse_curl_command(url)
            url = parsed["url"]
            req.headers = {**parsed["headers"], **req.headers}
            req.filename = req.filename or parsed.get("filename")
            req.source_kind = "curl"

        if req.cookies and "Cookie" not in req.headers and "cookie" not in req.headers:
            req.headers["Cookie"] = req.cookies
        if req.referer and "Referer" not in req.headers and "referer" not in req.headers:
            req.headers["Referer"] = req.referer

        # Check duplicate
        if not req.force_duplicate:
            dup = self.db.find_duplicate_by_url_or_hash(url, req.expected_sha256)
            if dup:
                existing = _row_to_record(dup)
                if Path(existing.file_path).exists():
                    self.db.record_saving(
                        "dedup",
                        f"Avoided duplicate transfer of {existing.filename}",
                        existing.total_bytes,
                        0,
                    )
                    self.records[existing.id] = existing
                    await self.broadcast_ui({"type": "DUPLICATE_AVOIDED", "download": _sanitize_record_dict(existing)})
                    return existing

        # Handle Zero-Download Video Slice directly if requested
        if req.slice_start is not None and req.slice_end is not None and req.slice_end > req.slice_start:
            return await self.start_video_slice_job(req)

        # If page URL / extractor site (e.g. YouTube / streaming sites via full yt-dlp muxing, or X/custom extractors)
        final_source_url = url
        extracted_thumb = req.thumbnail_url
        extracted_author = None
        extracted_title = req.media_title
        expected_sha = req.expected_sha256
        _direct_file_exts = (".m3u8", ".mpd", ".mp4", ".webm", ".mkv", ".zip", ".rar", ".7z", ".exe", ".pdf", ".iso", ".bin", ".m4a", ".mp3", ".flac")
        is_direct_media_url = any(x in url.lower().split("?", 1)[0] for x in _direct_file_exts)

        if (req.source_kind == "ytdlp" and not is_direct_media_url) or (
            not is_direct_media_url
            and req.source_kind in ("direct", "video_pinpoint", "auto")
            and _is_ytdlp_site_url(url)
        ):
            if req.source_kind != "live_dvr":
                req.source_kind = "ytdlp"
            if not req.filename:
                if extracted_title:
                    req.filename = f"{extracted_title.strip()[:90]}.mp4"
                else:
                    m_yt = re.search(r"(?:[?&]v=|/shorts/|/live/|youtu\.be/)([A-Za-z0-9_-]{11})", url)
                    req.filename = f"youtube_{m_yt.group(1)}.mp4" if m_yt else "stream_video.mp4"
        elif req.source_kind in ("ytdlp", "auto") or (
            not is_direct_media_url and req.source_kind in ("direct", "video_pinpoint")
        ):
            ext_plugin = self.extractors.match(url)
            if ext_plugin and ext_plugin.name in ("twitter_x", "ytdlp_universal") and (
                "x.com/" in url.lower() or "twitter.com/" in url.lower()
            ):
                try:
                    assets = await ext_plugin.extract(url, headers=req.headers)
                    if assets:
                        a = assets[0]
                        final_source_url = a.url
                        req.filename = req.filename or a.filename
                        extracted_thumb = extracted_thumb or a.thumbnail_url
                        extracted_author = a.extra_meta.get("author")
                        extracted_title = extracted_title or a.extra_meta.get("title")
                        expected_sha = expected_sha or a.expected_sha256
                        if a.media_type == "hls" and req.source_kind != "live_dvr":
                            req.source_kind = "hls"
                except Exception:
                    pass

        raw_name = req.filename or extract_filename_from_headers_or_url(final_source_url, {})
        save_dir, resolved_name, category = resolve_destination(
            self.db,
            url,
            raw_name,
            explicit_save_dir=req.save_dir,
            author=extracted_author,
            title=extracted_title,
        )
        save_dir.mkdir(parents=True, exist_ok=True)
        dest_path = self._unique_path(save_dir / resolved_name)

        now = time.time()
        dl_id = uuid.uuid4().hex[:12]
        default_conns = int(self.db.get_setting("default_connections", "12") or "12")
        resolved_kind = (
            "live_dvr"
            if req.source_kind == "live_dvr"
            else (
                "ytdlp"
                if req.source_kind == "ytdlp"
                else ("hls" if ".m3u8" in final_source_url.lower() else ("dash" if ".mpd" in final_source_url.lower() else req.source_kind))
            )
        )

        rec = DownloadRecord(
            id=dl_id,
            url=url,
            final_url=final_source_url,
            filename=dest_path.name,
            save_dir=str(save_dir),
            file_path=str(dest_path),
            status=DownloadStatus.QUEUED,
            tunnel_tier=req.preferred_tier or TunnelTier.DIRECT,
            connections=req.max_connections or default_conns,
            source_kind=resolved_kind,
            category=category,
            thumbnail_url=extracted_thumb,
            page_url=req.page_url,
            headers=req.headers,
            security=SecurityReport(expected_sha256=expected_sha),
            created_at=now,
            updated_at=now,
        )
        self.records[rec.id] = rec
        self.db.upsert_download(_record_to_db(rec))
        await self.broadcast_ui({"type": "DOWNLOAD_CREATED", "download": _sanitize_record_dict(rec)})

        self._launch_record(rec, req)
        return rec

    def _unique_path(self, candidate: Path) -> Path:
        if not candidate.exists():
            return candidate
        stem, suffix = candidate.stem, candidate.suffix
        for i in range(1, 500):
            alt = candidate.with_name(f"{stem} ({i}){suffix}")
            if not alt.exists():
                return alt
        return candidate.with_name(f"{stem}_{uuid.uuid4().hex[:6]}{suffix}")

    def _max_concurrent(self) -> int:
        try:
            return max(1, int(self.db.get_setting("max_concurrent_downloads", "4") or "4"))
        except Exception:
            return 4

    def _try_dispatch_queue(self) -> None:
        while self._queued_requests and len(self.active_bg_jobs) < self._max_concurrent():
            dl_id, req = self._queued_requests.pop(0)
            rec = self.records.get(dl_id)
            if rec and rec.status == DownloadStatus.QUEUED:
                self._start_record_now(rec, req)

    def _launch_record(self, rec: DownloadRecord, req: DownloadCreateRequest | None = None) -> None:
        if len(self.active_bg_jobs) >= self._max_concurrent():
            rec.status = DownloadStatus.QUEUED
            self._queued_requests.append((rec.id, req))
            return
        self._start_record_now(rec, req)

    def _start_record_now(self, rec: DownloadRecord, req: DownloadCreateRequest | None = None) -> None:
        if rec.source_kind == "ytdlp" or (req and (req.audio_format_ids or req.subtitle_langs)):
            eff_req = req or DownloadCreateRequest(url=rec.url, headers=rec.headers, preferred_tier=rec.tunnel_tier, source_kind=rec.source_kind)
            job = asyncio.create_task(self._run_multitrack_media(rec, eff_req))
            self.active_bg_jobs[rec.id] = job
            return
        if rec.source_kind == "live_dvr" or (rec.source_kind == "hls" and req and req.source_kind == "live_dvr"):
            job = asyncio.create_task(self._run_live_dvr(rec))
            self.active_bg_jobs[rec.id] = job
            return
        if rec.source_kind in ("hls", "dash"):
            job = asyncio.create_task(self._run_hls_or_dash(rec, req))
            self.active_bg_jobs[rec.id] = job
            return

        task = WorkStealingTask(
            record=rec,
            tunnel=self.tunnel,
            global_throttle=self.global_throttle,
            on_update=self._on_record_update,
            on_refresh_url=self._refresh_expired_url,
        )
        if req:
            task.set_mirrors(req.mirrors)
            task.set_bypass_quarantine(req.bypass_quarantine)
            if req.speed_limit_bps > 0:
                task.task_throttle.set_limit(req.speed_limit_bps)
        self.active_tasks[rec.id] = task
        job = asyncio.create_task(self._run_and_finalize(task, req))
        self.active_bg_jobs[rec.id] = job

    async def _refresh_expired_url(self, rec: DownloadRecord) -> str | None:
        if rec.page_url:
            ext = self.extractors.match(rec.page_url)
            if ext:
                try:
                    assets = await ext.extract(rec.page_url, headers=rec.headers)
                    if assets:
                        return assets[0].url
                except Exception:
                    pass
        return None

    async def _run_and_finalize(self, task: WorkStealingTask, req: DownloadCreateRequest | None) -> None:
        try:
            rec = await task.run()
            if rec.status == DownloadStatus.COMPLETED:
                await self._post_complete_pipeline(rec, req)
        finally:
            self.active_tasks.pop(task.record.id, None)
            self.active_bg_jobs.pop(task.record.id, None)
            self._try_dispatch_queue()

    async def _run_multitrack_media(self, rec: DownloadRecord, req: DownloadCreateRequest) -> None:
        cancel_ev = threading.Event()
        self._ytdlp_cancels[rec.id] = cancel_ev
        loop = asyncio.get_running_loop()
        last_emit = [0.0]
        handed_off = False

        def _sync_progress(info: dict[str, Any]) -> None:
            if cancel_ev.is_set() or rec.id in self._deleted_ids:
                return
            st = info.get("status", "downloading")
            if st == "merging":
                rec.status = DownloadStatus.MERGING
                rec.speed_bps = 0.0
                now_m = time.monotonic()
                if now_m - last_emit[0] >= 0.15:
                    last_emit[0] = now_m
                    try:
                        loop.call_soon_threadsafe(lambda: asyncio.create_task(self._on_record_update(rec)))
                    except RuntimeError:
                        pass
                return
            if st == "downloading":
                dl = int(info.get("downloaded_bytes") or 0)
                tot = int(info.get("total_bytes") or 0)
                spd = float(info.get("speed_bps") or 0.0)
                eta = info.get("eta")
                rec.status = DownloadStatus.DOWNLOADING
                rec.downloaded_bytes = dl
                if tot > 0:
                    rec.total_bytes = tot
                    rec.progress = round(min(99.0, (dl / tot) * 100.0), 2)
                rec.speed_bps = spd
                rec.eta_seconds = float(eta) if eta is not None else None
                now_m = time.monotonic()
                if now_m - last_emit[0] >= 0.35:
                    last_emit[0] = now_m
                    try:
                        loop.call_soon_threadsafe(lambda: asyncio.create_task(self._on_record_update(rec)))
                    except RuntimeError:
                        pass

        try:
            rec.status = DownloadStatus.PROBING
            await self._on_record_update(rec)
            proxy = await self.tunnel.resolve_proxy_url(rec.url)
            audio_only = bool(req.post_convert and req.post_convert.lower() in ("mp3", "flac", "opus", "podcast"))
            out_path = await download_multitrack_media(
                rec.url,
                Path(rec.file_path),
                video_format_id=req.format_id,
                audio_format_ids=req.audio_format_ids,
                subtitle_langs=req.subtitle_langs,
                headers=rec.headers,
                proxy=proxy,
                connections=rec.connections,
                audio_only=audio_only,
                cancel_event=cancel_ev,
                on_progress=_sync_progress,
            )
            if rec.id in self._deleted_ids or cancel_ev.is_set():
                return
            rec.file_path = str(out_path)
            rec.filename = out_path.name
            sz = out_path.stat().st_size if out_path.exists() else 0
            rec.total_bytes = sz
            rec.downloaded_bytes = sz
            rec.progress = 100.0
            rec.speed_bps = 0.0
            rec.eta_seconds = 0.0
            if out_path.exists():
                hashes = await compute_hashes(out_path)
                rec.security.magic_verified = True
                rec.security.sha256 = hashes["sha256"]
                rec.security.md5 = hashes["md5"]
                rec.security.crc32 = hashes["crc32"]
            rec.status = DownloadStatus.COMPLETED
            rec.completed_at = time.time()
            await self._post_complete_pipeline(rec, req)
        except (DownloadCancelledError, asyncio.CancelledError):
            if rec.id not in self._deleted_ids and rec.status != DownloadStatus.PAUSED:
                rec.status = DownloadStatus.PAUSED
                rec.speed_bps = 0.0
                await self._on_record_update(rec)
        except Exception as exc:
            if rec.id not in self._deleted_ids:
                # Universal embed fallback for unsupported non-.com sites (e.g. VOE / embed players)
                if "youtube.com" not in rec.url.lower() and "youtu.be" not in rec.url.lower():
                    try:
                        proxy = await self.tunnel.resolve_proxy_url(rec.url)
                        sniffed = await sniff_embed_media_url(rec.url, headers=rec.headers, proxy=proxy)
                    except Exception:
                        sniffed = None
                    if sniffed:
                        media_url, kind = sniffed
                        rec.page_url = rec.page_url or rec.url
                        rec.final_url = media_url
                        if "Referer" not in rec.headers and "referer" not in rec.headers:
                            rec.headers["Referer"] = rec.page_url
                        if kind in ("hls", "dash"):
                            rec.source_kind = kind
                            handed_off = True
                            self._ytdlp_cancels.pop(rec.id, None)
                            await self._run_hls_or_dash(rec, req)
                            return
                        rec.source_kind = "direct"
                        handed_off = True
                        self._ytdlp_cancels.pop(rec.id, None)
                        self._start_record_now(rec, None)
                        return
                rec.status = DownloadStatus.ERROR
                rec.error_message = str(exc)
                rec.speed_bps = 0.0
                await self._on_record_update(rec)
        finally:
            self._ytdlp_cancels.pop(rec.id, None)
            if not handed_off:
                self.active_bg_jobs.pop(rec.id, None)
                self._try_dispatch_queue()

    async def _post_complete_pipeline(self, rec: DownloadRecord, req: DownloadCreateRequest | None) -> None:
        fpath = Path(rec.file_path)
        if not fpath.exists() or rec.status == DownloadStatus.QUARANTINED or rec.security.checksum_match is False:
            return

        # Optional SponsorBlock / Media Studio conversion
        if req and (req.post_convert or req.sponsorblock):
            try:
                rec.status = DownloadStatus.MERGING
                await self._on_record_update(rec)
                sb_segs = []
                if req.sponsorblock:
                    m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", rec.url)
                    if m:
                        sb_segs = await fetch_sponsorblock_segments(m.group(1))
                mode = req.post_convert or "mp4"
                out_path = await convert_or_master(fpath, mode, title=rec.filename, sponsor_segments=sb_segs)
                rec.file_path = str(out_path)
                rec.filename = out_path.name
                rec.total_bytes = out_path.stat().st_size
                rec.downloaded_bytes = rec.total_bytes
            except Exception as exc:
                rec.error_message = f"Post-processing warning: {exc}"

        # Optional Auto-Archive Extraction
        auto_ext = (req.auto_extract if req else True) and self.db.get_setting("auto_extract_archives", "1") == "1"
        if auto_ext:
            try:
                del_after = self.db.get_setting("delete_archive_after_extract", "0") == "1"
                extracted_dir = await auto_extract_archive(Path(rec.file_path), self.db, delete_after=del_after)
                if extracted_dir:
                    rec.category = f"{rec.category} (Extracted)"
            except Exception as exc:
                rec.error_message = f"Archive extract note: {exc}"

        rec.status = DownloadStatus.COMPLETED
        rec.completed_at = rec.completed_at or time.time()
        await self._on_record_update(rec)

    async def _run_hls_or_dash(self, rec: DownloadRecord, req: DownloadCreateRequest | None) -> None:
        try:
            rec.status = DownloadStatus.PROBING
            await self._on_record_update(rec)
            dest_mp4 = Path(rec.file_path).with_suffix(".mp4")
            rec.file_path = str(dest_mp4)
            rec.filename = dest_mp4.name

            audio_segs = None
            if rec.source_kind == "dash":
                probe = await self.tunnel.probe(rec.final_url, headers=rec.headers, preferred_tier=rec.tunnel_tier if rec.tunnel_tier != TunnelTier.DIRECT else None)
                tier = probe.tunnel_tier
                _, _, raw = await self.tunnel.fetch_full_bytes(probe.final_url, headers=rec.headers, tier=tier)
                segs = parse_mpd(raw.decode("utf-8", errors="replace"), probe.final_url)
            else:
                _, pl, audio_pl, tier = await resolve_hls_master_tracks(
                    rec.final_url, self.tunnel, headers=rec.headers, preferred_tier=rec.tunnel_tier if rec.tunnel_tier != TunnelTier.DIRECT else None
                )
                if pl.is_live:
                    rec.source_kind = "live_dvr"
                    await self._run_live_dvr(rec)
                    return
                segs = pl.segments
                audio_segs = audio_pl.segments if audio_pl else None

            rec.tunnel_tier = tier
            rec.status = DownloadStatus.DOWNLOADING
            rec.segments = [SegmentState(index=i, start=i, end=i, state="pending") for i in range(len(segs))]
            await self._on_record_update(rec)

            start_t = time.monotonic()

            async def _prog(done_cnt: int, total_cnt: int, fetched_bytes: int) -> None:
                elapsed = max(0.1, time.monotonic() - start_t)
                rec.downloaded_bytes = fetched_bytes
                rec.total_bytes = int((fetched_bytes / max(1, done_cnt)) * total_cnt)
                rec.progress = round((done_cnt / max(1, total_cnt)) * 100.0, 2)
                rec.speed_bps = round(fetched_bytes / elapsed, 2)
                for s in rec.segments[:min(done_cnt, len(rec.segments))]:
                    s.state = "done"
                    s.downloaded = 1
                await self._on_record_update(rec)

            total_bytes = await download_hls_segments_to_mp4(
                segs,
                dest_mp4,
                self.tunnel,
                tier,
                headers=rec.headers,
                concurrency=min(16, max(10, rec.connections)),
                on_progress=_prog,
                audio_segments=audio_segs,
            )
            hashes = await compute_hashes(dest_mp4)
            rec.total_bytes = dest_mp4.stat().st_size if dest_mp4.exists() else total_bytes
            rec.downloaded_bytes = rec.total_bytes
            rec.progress = 100.0
            rec.speed_bps = 0.0
            rec.security.magic_verified = True
            rec.security.detected_type = "mp4_mov_media"
            rec.security.sha256 = hashes["sha256"]
            rec.security.md5 = hashes["md5"]
            rec.security.crc32 = hashes["crc32"]
            rec.status = DownloadStatus.COMPLETED
            rec.completed_at = time.time()
            await self._post_complete_pipeline(rec, req)
        except Exception as exc:
            rec.status = DownloadStatus.ERROR
            rec.error_message = str(exc)
            rec.speed_bps = 0.0
            await self._on_record_update(rec)
        finally:
            self.active_bg_jobs.pop(rec.id, None)
            self._try_dispatch_queue()

    async def _run_live_dvr(self, rec: DownloadRecord) -> None:
        dest_mp4 = Path(rec.file_path).with_suffix(".mp4")
        rec.file_path = str(dest_mp4)
        rec.filename = dest_mp4.name
        dvr = LiveDvrRecorder(rec.final_url, dest_mp4, self.tunnel, headers=rec.headers)
        self.active_dvr[rec.id] = dvr
        rec.status = DownloadStatus.DOWNLOADING
        await self._on_record_update(rec)
        t0 = time.monotonic()

        async def _tick(bytes_rec: int, dur_rec: float) -> None:
            rec.downloaded_bytes = bytes_rec
            rec.total_bytes = bytes_rec
            rec.speed_bps = round(bytes_rec / max(0.1, time.monotonic() - t0), 2)
            rec.category = f"Live DVR ({dur_rec:.0f}s)"
            await self._on_record_update(rec)

        try:
            out_path = await dvr.run(on_tick=_tick)
            rec.total_bytes = out_path.stat().st_size if out_path.exists() else rec.downloaded_bytes
            rec.downloaded_bytes = rec.total_bytes
            rec.progress = 100.0
            rec.speed_bps = 0.0
            rec.status = DownloadStatus.COMPLETED
            rec.completed_at = time.time()
            await self._on_record_update(rec)
        except Exception as exc:
            rec.status = DownloadStatus.ERROR
            rec.error_message = str(exc)
            await self._on_record_update(rec)
        finally:
            self.active_dvr.pop(rec.id, None)
            self.active_bg_jobs.pop(rec.id, None)
            self._try_dispatch_queue()

    async def start_video_slice_job(self, req: DownloadCreateRequest) -> DownloadRecord:
        assert req.slice_start is not None and req.slice_end is not None
        raw_name = req.filename or f"slice_{int(req.slice_start)}s_{int(req.slice_end)}s.mp4"
        save_dir, resolved_name, _ = resolve_destination(self.db, req.url, raw_name, explicit_save_dir=req.save_dir)
        dest_path = self._unique_path(save_dir / Path(resolved_name).with_suffix(".mp4").name)
        now = time.time()
        rec = DownloadRecord(
            id=uuid.uuid4().hex[:12],
            url=req.url,
            final_url=req.url,
            filename=dest_path.name,
            save_dir=str(save_dir),
            file_path=str(dest_path),
            status=DownloadStatus.DOWNLOADING,
            source_kind="video_slice",
            category="Video Slicer",
            headers=req.headers,
            created_at=now,
            updated_at=now,
        )
        self.records[rec.id] = rec
        await self._on_record_update(rec)

        async def _slice_job() -> None:
            try:
                res = await slice_remote_video(
                    req.url,
                    req.slice_start or 0.0,
                    req.slice_end or 10.0,
                    dest_path,
                    self.tunnel,
                    self.db,
                    headers=req.headers,
                    preferred_tier=req.preferred_tier,
                )
                sz = dest_path.stat().st_size if dest_path.exists() else res.get("bytes_fetched", 0)
                hashes = await compute_hashes(dest_path) if dest_path.exists() else {}
                rec.total_bytes = sz
                rec.downloaded_bytes = sz
                rec.progress = 100.0
                rec.security.sha256 = hashes.get("sha256")
                rec.security.magic_verified = True
                rec.status = DownloadStatus.COMPLETED
                rec.completed_at = time.time()
                await self._on_record_update(rec)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                rec.status = DownloadStatus.ERROR
                rec.error_message = str(exc)
                await self._on_record_update(rec)
            finally:
                self.active_bg_jobs.pop(rec.id, None)
                self._try_dispatch_queue()

        self.active_bg_jobs[rec.id] = asyncio.create_task(_slice_job())
        return rec

    async def pause_download(self, download_id: str) -> DownloadRecord:
        rec = self.records[download_id]
        self._queued_requests = [(qid, qreq) for qid, qreq in self._queued_requests if qid != download_id]
        if download_id in self.active_tasks:
            self.active_tasks[download_id].pause()
        if download_id in self.active_dvr:
            self.active_dvr[download_id].stop()
        if download_id in self._ytdlp_cancels:
            self._ytdlp_cancels[download_id].set()
        if download_id not in self.active_tasks and download_id not in self.active_dvr and download_id not in self._ytdlp_cancels:
            bg = self.active_bg_jobs.pop(download_id, None)
            if bg and not bg.done():
                bg.cancel()
        rec.status = DownloadStatus.PAUSED
        rec.speed_bps = 0.0
        await self._on_record_update(rec)
        self._try_dispatch_queue()
        return rec

    async def stop_live_dvr(self, download_id: str) -> DownloadRecord:
        rec = self.records[download_id]
        if download_id in self.active_dvr:
            self.active_dvr[download_id].stop()
        return rec

    async def refresh_download_url(self, download_id: str, new_url: str | None = None) -> DownloadRecord:
        rec = self.records[download_id]
        resolved = (new_url or "").strip() or await self._refresh_expired_url(rec)
        if not resolved:
            raise ValueError("No new URL provided and no extractor matched source page")
        if download_id in self.active_tasks:
            self.active_tasks[download_id].pause()
        prev_job = self.active_bg_jobs.get(download_id)
        if prev_job and not prev_job.done():
            try:
                await asyncio.wait_for(asyncio.shield(prev_job), timeout=2.0)
            except Exception:
                prev_job.cancel()
        if not rec.page_url and rec.url != resolved:
            rec.page_url = rec.url
        rec.url = resolved
        rec.final_url = resolved
        rec.error_message = None
        should_reset = (
            rec.status == DownloadStatus.COMPLETED
            or rec.completed_at is not None
            or rec.progress >= 100.0
            or not Path(rec.file_path).exists()
            or not rec.segments
        )
        if should_reset:
            rec.segments = []
            rec.downloaded_bytes = 0
            rec.total_bytes = 0
            rec.progress = 0.0
            rec.completed_at = None
        rec.status = DownloadStatus.QUEUED
        await self._on_record_update(rec)
        req = DownloadCreateRequest(
            url=resolved,
            headers=rec.headers,
            preferred_tier=rec.tunnel_tier,
            max_connections=rec.connections,
            source_kind=rec.source_kind,
        )
        self._launch_record(rec, req)
        return rec

    async def resume_download(self, download_id: str, bypass_quarantine: bool = False) -> DownloadRecord:
        rec = self.records[download_id]
        if rec.status in (
            DownloadStatus.COMPLETED,
            DownloadStatus.DOWNLOADING,
            DownloadStatus.PROBING,
            DownloadStatus.QUEUED,
            DownloadStatus.MERGING,
            DownloadStatus.VERIFYING,
            DownloadStatus.EXTRACTING,
        ):
            return rec
        prev_job = self.active_bg_jobs.get(download_id)
        if prev_job and not prev_job.done():
            try:
                await asyncio.wait_for(asyncio.shield(prev_job), timeout=2.0)
            except Exception:
                prev_job.cancel()
        if bypass_quarantine:
            rec.security.is_suspicious = False
            rec.error_message = None
        rec.status = DownloadStatus.QUEUED
        await self._on_record_update(rec)
        req = DownloadCreateRequest(
            url=rec.url,
            bypass_quarantine=bypass_quarantine,
            headers=rec.headers,
            preferred_tier=rec.tunnel_tier,
            max_connections=rec.connections,
            source_kind=rec.source_kind,
        )
        self._launch_record(rec, req)
        return rec

    async def delete_download(self, download_id: str, delete_file: bool = False) -> None:
        self._deleted_ids.add(download_id)
        self._queued_requests = [(qid, qreq) for qid, qreq in self._queued_requests if qid != download_id]
        if download_id in self.active_tasks:
            self.active_tasks[download_id].cancel()
        if download_id in self.active_dvr:
            self.active_dvr[download_id].stop()
        if download_id in self._ytdlp_cancels:
            self._ytdlp_cancels[download_id].set()
        bg = self.active_bg_jobs.pop(download_id, None)
        if bg and not bg.done():
            if download_id not in self.active_tasks and download_id not in self.active_dvr and download_id not in self._ytdlp_cancels:
                bg.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(bg), timeout=2.0)
            except Exception:
                bg.cancel()
                try:
                    await asyncio.gather(bg, return_exceptions=True)
                except Exception:
                    pass
        rec = self.records.pop(download_id, None)
        self.db.delete_download(download_id)
        if delete_file and rec and Path(rec.file_path).exists():
            try:
                Path(rec.file_path).unlink()
            except Exception:
                pass
        await self.broadcast_ui({"type": "DOWNLOAD_DELETED", "id": download_id})
        self._try_dispatch_queue()

    async def clear_completed_downloads(self, delete_files: bool = False) -> list[str]:
        mem_ids = [dl_id for dl_id, rec in list(self.records.items()) if rec.status == DownloadStatus.COMPLETED]
        for dl_id in mem_ids:
            self._deleted_ids.add(dl_id)
            rec = self.records.pop(dl_id, None)
            if delete_files and rec and Path(rec.file_path).exists():
                try:
                    Path(rec.file_path).unlink()
                except Exception:
                    pass
        db_ids = self.db.delete_completed_downloads()
        cleared_ids = sorted(set(mem_ids) | set(db_ids))
        for dl_id in cleared_ids:
            self._deleted_ids.add(dl_id)
        if cleared_ids:
            await self.broadcast_ui({"type": "DOWNLOADS_BULK_DELETED", "ids": cleared_ids})
        return cleared_ids

    async def verify_virustotal(self, download_id: str) -> DownloadRecord:
        rec = self.records[download_id]
        if not rec.security.sha256 and Path(rec.file_path).exists():
            hashes = await compute_hashes(rec.file_path)
            rec.security.sha256 = hashes["sha256"]
            rec.security.md5 = hashes["md5"]
            rec.security.crc32 = hashes["crc32"]
        api_key = self.db.get_setting("virustotal_api_key", "")
        vt = await check_virustotal_hash(rec.security.sha256 or "", api_key)
        rec.security.vt_status = str(vt["status"])
        rec.security.vt_positives = int(vt["positives"])
        rec.security.vt_total = int(vt["total"])
        await self._on_record_update(rec)
        return rec

    async def convert_download_media(self, download_id: str, mode: str) -> DownloadRecord:
        rec = self.records[download_id]
        out_path = await convert_or_master(Path(rec.file_path), mode, title=rec.filename)
        new_rec = DownloadRecord(
            id=uuid.uuid4().hex[:12],
            url=rec.url,
            final_url=rec.final_url,
            filename=out_path.name,
            save_dir=str(out_path.parent),
            file_path=str(out_path),
            status=DownloadStatus.COMPLETED,
            total_bytes=out_path.stat().st_size,
            downloaded_bytes=out_path.stat().st_size,
            progress=100.0,
            source_kind="media_studio",
            category=f"Studio ({mode.upper()})",
            thumbnail_url=rec.thumbnail_url,
            created_at=time.time(),
            updated_at=time.time(),
            completed_at=time.time(),
        )
        await self._on_record_update(new_rec)
        return new_rec

    async def add_torrent(self, req: TorrentAddRequest) -> dict[str, Any]:
        save_dir = Path(req.save_dir or self.db.get_setting("default_save_dir") or DEFAULT_DOWNLOAD_DIR) / "Torrents"
        sess = TorrentSession(save_dir, req.magnet_or_path, selected_files=req.selected_files, sequential=req.sequential)
        self.torrents[sess.info_hash_hex] = sess
        self._torrent_tasks[sess.info_hash_hex] = asyncio.create_task(sess.start())
        await self.broadcast_ui({"type": "TORRENT_ADDED", "torrent": sess.to_dict()})
        return sess.to_dict()

    async def resume_torrent(self, info_hash: str) -> dict[str, Any]:
        sess = self.torrents[info_hash]
        existing = self._torrent_tasks.get(info_hash)
        if existing and not existing.done():
            return sess.to_dict()
        sess.resume()
        self._torrent_tasks[info_hash] = asyncio.create_task(sess.start())
        return sess.to_dict()

    async def record_radar_item(self, item: RadarItem) -> None:
        self.db.upsert_radar_item(item.id, item.model_dump(), item.captured_at)
        await self.broadcast_ui({"type": "RADAR_UPDATE", "item": item.model_dump()})

    def update_settings(self, payload: SettingsPayload) -> dict[str, str]:
        data = payload.model_dump(exclude_none=True)
        for k, v in data.items():
            val = "1" if v is True else ("0" if v is False else str(v))
            self.db.set_setting(k, val)
        if payload.global_speed_limit_bps is not None:
            self.global_throttle.set_limit(payload.global_speed_limit_bps)
        self._try_dispatch_queue()
        return self.db.get_all_settings()
