"""AIMD Work-Stealing Multi-Segment Downloader operating across Tier 1/2 (curl_cffi) and Tier 3 (Browser VPN Relay)."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import unquote, urlparse

from curl_cffi.requests import AsyncSession

from core.engine.disk_writer import OffsetDiskWriter
from core.engine.security import compute_hashes, inspect_magic_bytes
from core.engine.throttle import TokenBucketThrottle
from core.engine.tunnel import AdaptiveTunnelResolver, ProbeResult, create_session
from core.models import (
    DownloadRecord,
    DownloadStatus,
    SegmentState,
    TunnelTier,
    WorkerTelemetry,
)

StealCallback = Callable[[], Awaitable[None]] | None


def extract_filename_from_headers_or_url(url: str, headers: dict[str, str]) -> str:
    cd = headers.get("content-disposition", "")
    if cd:
        # RFC 5987 filename*=UTF-8''...
        m_star = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)", cd)
        if m_star:
            name = unquote(m_star.group(1)).strip().strip('"')
            if name:
                return _sanitize_filename(name)
        m_plain = re.search(r'filename\s*=\s*"?([^";]+)"?', cd)
        if m_plain:
            name = unquote(m_plain.group(1)).strip()
            if name:
                return _sanitize_filename(name)
    parsed = urlparse(url)
    base = unquote(Path(parsed.path).name)
    if base and base not in ("/", "."):
        return _sanitize_filename(base)
    return "download.bin"


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().strip(".")
    return cleaned[:180] or "download.bin"


@dataclass
class _MutableSegment:
    index: int
    start: int
    end: int  # inclusive; -1 when unknown total length
    downloaded: int = 0
    state: str = "pending"  # pending | active | stealing | done | error
    worker_id: int | None = None
    speed_bps: float = 0.0
    steal_flash_until: float = 0.0

    @property
    def cursor(self) -> int:
        return self.start + self.downloaded

    @property
    def remaining(self) -> int:
        if self.end < 0:
            return 0
        return max(0, (self.end - self.start + 1) - self.downloaded)

    def to_model(self) -> SegmentState:
        display_state = "stealing" if (self.state == "active" and time.monotonic() < self.steal_flash_until) else self.state
        return SegmentState(
            index=self.index,
            start=self.start,
            end=self.end,
            downloaded=self.downloaded,
            state=display_state,
            worker_id=self.worker_id,
            speed_bps=self.speed_bps,
        )


class WorkStealingTask:
    """Executes one multi-segment download with dynamic work-stealing, AIMD scaling, and zero-merge writes."""

    def __init__(
        self,
        record: DownloadRecord,
        tunnel: AdaptiveTunnelResolver,
        global_throttle: TokenBucketThrottle,
        on_update: Callable[[DownloadRecord], Awaitable[None]] | None = None,
        on_refresh_url: Callable[[DownloadRecord], Awaitable[str | None]] | None = None,
        min_steal_bytes: int = 256 * 1024,
        worker_chunk_delay_hook: Callable[[int], Awaitable[None]] | None = None,
    ) -> None:
        self.record = record
        self.tunnel = tunnel
        self.global_throttle = global_throttle
        self.task_throttle = TokenBucketThrottle(0)
        self.on_update = on_update
        self.on_refresh_url = on_refresh_url
        self.min_steal_bytes = min_steal_bytes
        self.worker_chunk_delay_hook = worker_chunk_delay_hook

        self._segments: list[_MutableSegment] = []
        self._seg_lock = asyncio.Lock()
        self._pause_event = asyncio.Event()
        self._pause_event.set()
        self._paused = False
        self._cancelled = False
        self._writer: OffsetDiskWriter | None = None
        self._workers_meta: dict[int, WorkerTelemetry] = {}
        self._mirrors: list[str] = []
        self._active_url: str = record.final_url or record.url
        self._first_512_checked: bool = record.security.magic_verified
        self._bypass_quarantine: bool = False
        self._running_task: asyncio.Task[None] | None = None
        self._steal_count: int = 0
        self._last_emit: float = 0.0
        self._bytes_since_tick: int = 0
        self._last_speed_tick: float = time.monotonic()
        self._priority_offset: int | None = None
        self._backoff_until: float = 0.0

    def set_mirrors(self, mirrors: list[str]) -> None:
        self._mirrors = [m for m in mirrors if m and m != self.record.url]

    def set_bypass_quarantine(self, bypass: bool) -> None:
        self._bypass_quarantine = bypass

    def pause(self) -> None:
        self._paused = True
        self._pause_event.clear()

    def cancel(self) -> None:
        self._cancelled = True
        self._pause_event.set()

    def bump_byte_priority(self, offset: int) -> None:
        """Promote the segment containing `offset` for Stream-While-Downloading responsiveness."""
        self._priority_offset = max(0, int(offset))
        for seg in self._segments:
            if seg.start <= offset <= seg.end and seg.state == "pending":
                seg.steal_flash_until = time.monotonic() + 0.5
                break

    def _restore_segments_from_record(self) -> None:
        if self.record.segments:
            self._segments = [
                _MutableSegment(
                    index=s.index,
                    start=s.start,
                    end=s.end,
                    downloaded=s.downloaded,
                    state="pending" if s.state in ("active", "stealing", "error") else s.state,
                    worker_id=None,
                )
                for s in self.record.segments
            ]

    def _build_initial_segments(self, total_bytes: int, accept_ranges: bool, num_workers: int, stream_priority: bool) -> None:
        if total_bytes <= 0 or not accept_ranges or num_workers <= 1 or total_bytes < 512 * 1024:
            self._segments = [_MutableSegment(index=0, start=0, end=total_bytes - 1 if total_bytes > 0 else -1)]
            return

        segs: list[_MutableSegment] = []
        cursor = 0
        idx = 0
        # Head+Tail prioritization for instant playback within seconds
        if stream_priority and total_bytes > 3 * 1024 * 1024:
            head_end = min(total_bytes - 1, 1024 * 1024 - 1)
            segs.append(_MutableSegment(index=idx, start=0, end=head_end))
            idx += 1
            tail_start = max(head_end + 1, total_bytes - 512 * 1024)
            tail_seg = _MutableSegment(index=9999, start=tail_start, end=total_bytes - 1)
            body_start = head_end + 1
            body_end = tail_start - 1
            body_workers = max(1, num_workers - 2)
            body_len = body_end - body_start + 1
            if body_len > 0:
                slice_sz = body_len // body_workers
                cur = body_start
                for i in range(body_workers):
                    s_end = body_end if i == body_workers - 1 else (cur + slice_sz - 1)
                    if s_end >= cur:
                        segs.append(_MutableSegment(index=idx, start=cur, end=s_end))
                        idx += 1
                    cur = s_end + 1
            tail_seg.index = idx
            # Put tail right after head so workers grab Head -> Tail -> Body!
            segs.insert(1, tail_seg)
            for i, s in enumerate(segs):
                s.index = i
            self._segments = segs
            return

        slice_size = total_bytes // num_workers
        for i in range(num_workers):
            end = total_bytes - 1 if i == num_workers - 1 else cursor + slice_size - 1
            segs.append(_MutableSegment(index=i, start=cursor, end=end))
            cursor = end + 1
        self._segments = segs

    def _sync_record_snapshot(self, force: bool = False) -> None:
        now = time.monotonic()
        elapsed = now - self._last_speed_tick
        if elapsed >= 0.45 or force:
            if elapsed > 0:
                inst_speed = self._bytes_since_tick / elapsed
                self.record.speed_bps = round(
                    0.35 * self.record.speed_bps + 0.65 * inst_speed if self.record.speed_bps > 0 else inst_speed,
                    2,
                )
                self._bytes_since_tick = 0
                self._last_speed_tick = now

        total_dl = sum(s.downloaded for s in self._segments)
        self.record.downloaded_bytes = total_dl
        if self.record.total_bytes > 0:
            self.record.progress = min(100.0, round((total_dl / self.record.total_bytes) * 100.0, 2))
            rem = max(0, self.record.total_bytes - total_dl)
            self.record.eta_seconds = round(rem / self.record.speed_bps, 1) if self.record.speed_bps > 1 else None
        else:
            self.record.progress = 0.0
            self.record.eta_seconds = None

        # Stream ready when first 512 KB and tail (if known) are downloaded
        if self._segments and self._segments[0].downloaded >= min(256 * 1024, self.record.total_bytes or 256 * 1024):
            self.record.stream_ready = True

        self.record.segments = [s.to_model() for s in sorted(self._segments, key=lambda x: x.start)]
        self.record.workers = list(self._workers_meta.values())
        self.record.updated_at = time.time()

    async def _emit(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_emit) < 0.25:
            return
        self._last_emit = now
        self._sync_record_snapshot(force=force)
        if self.on_update:
            await self.on_update(self.record)

    async def _acquire_next_segment(self, worker_id: int) -> _MutableSegment | None:
        """Pick priority/next pending segment, or STEAL half of the slowest active segment!"""
        async with self._seg_lock:
            if self._priority_offset is not None:
                po = self._priority_offset
                for seg in self._segments:
                    if seg.state == "pending" and seg.start <= po <= seg.end and seg.remaining > 0:
                        self._priority_offset = None
                        seg.state = "active"
                        seg.worker_id = worker_id
                        return seg
                self._priority_offset = None

            for seg in self._segments:
                if seg.state == "pending" and (seg.end < 0 or seg.remaining > 0):
                    seg.state = "active"
                    seg.worker_id = worker_id
                    return seg

            # Work-Stealing: find active segment with largest remaining bytes > 2 * min_steal_bytes
            candidates = [s for s in self._segments if s.state == "active" and s.end > 0 and s.remaining >= self.min_steal_bytes * 2]
            if not candidates:
                return None
            victim = max(candidates, key=lambda s: s.remaining)
            rem = victim.remaining
            split_delta = rem // 2
            new_start = victim.cursor + split_delta
            old_end = victim.end
            if new_start > old_end:
                return None

            victim.end = new_start - 1
            victim.steal_flash_until = time.monotonic() + 0.75
            stolen = _MutableSegment(
                index=len(self._segments),
                start=new_start,
                end=old_end,
                downloaded=0,
                state="active",
                worker_id=worker_id,
                steal_flash_until=time.monotonic() + 0.75,
            )
            self._segments.append(stolen)
            self._steal_count += 1
            return stolen

    async def _write_and_check(self, seg: _MutableSegment, offset: int, data: bytes, worker_id: int, w_start_time: float) -> bool:
        """Write chunk via OffsetDiskWriter, apply throttle & security magic-byte check. Returns False if aborted."""
        if not data:
            return True
        if self._paused or self._cancelled:
            return False

        if self.global_throttle.rate > 0:
            await self.global_throttle.acquire(len(data))
        if self.task_throttle.rate > 0:
            await self.task_throttle.acquire(len(data))

        if self._paused or self._cancelled:
            return False

        # Trim data if segment was stolen by another worker while bytes were in flight!
        async with self._seg_lock:
            if seg.end >= 0:
                allowed = (seg.end - offset) + 1
                if allowed <= 0:
                    return False
                if len(data) > allowed:
                    data = data[:allowed]

        assert self._writer is not None
        await self._writer.write_at(offset, data)

        # Pre-flight 512-byte Magic-Byte Spoof Guard when writing byte 0
        if offset == 0 and not self._first_512_checked:
            head_bytes = await self._writer.read_at(0, 512)
            if len(head_bytes) >= min(64, self.record.total_bytes or 64):
                self._first_512_checked = True
                verdict = inspect_magic_bytes(head_bytes, self.record.filename, self.record.mime_type)
                verdict.expected_sha256 = self.record.security.expected_sha256
                self.record.security = verdict
                if verdict.is_suspicious and not self._bypass_quarantine:
                    self.record.status = DownloadStatus.QUARANTINED
                    self.record.error_message = verdict.reason
                    self._paused = True
                    self._pause_event.clear()
                    await self._emit(force=True)
                    return False

        seg.downloaded += len(data)
        self._bytes_since_tick += len(data)
        elapsed = max(0.01, time.monotonic() - w_start_time)
        seg.speed_bps = round(seg.downloaded / elapsed, 2)
        self._workers_meta[worker_id] = WorkerTelemetry(
            worker_id=worker_id,
            segment_index=seg.index,
            start=seg.start,
            end=seg.end,
            cursor=seg.cursor,
            speed_bps=seg.speed_bps,
            state="stealing" if time.monotonic() < seg.steal_flash_until else "active",
            steal_count=self._steal_count,
            protocol=self.record.http_protocol,
        )
        await self._emit(force=False)
        return True

    async def _stream_to_writer(
        self,
        seg: _MutableSegment,
        worker_id: int,
        w_start: float,
        start_offset: int,
        chunk_iter: object,
        on_abort: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        coalesce_limit = 524_288 if self.worker_chunk_delay_hook is None else 0
        pending = bytearray()
        pending_off = start_offset

        async def _flush() -> bool:
            nonlocal pending_off
            if not pending:
                return True
            data_bytes = bytes(pending)
            pending.clear()
            ok = await self._write_and_check(seg, pending_off, data_bytes, worker_id, w_start)
            pending_off += len(data_bytes)
            return ok

        async for chunk in chunk_iter:  # type: ignore[attr-defined]
            if self.worker_chunk_delay_hook:
                await self.worker_chunk_delay_hook(worker_id)
            if not chunk:
                continue
            if seg.end >= 0:
                cur_total_pos = pending_off + len(pending)
                allowed = (seg.end - cur_total_pos) + 1
                if allowed <= 0:
                    await _flush()
                    if on_abort:
                        await on_abort()
                    break
                if len(chunk) > allowed:
                    chunk = chunk[:allowed]

            pending.extend(chunk)
            should_flush = (
                coalesce_limit == 0
                or (pending_off == 0 and not self._first_512_checked and len(pending) >= 512)
                or len(pending) >= coalesce_limit
                or (seg.end >= 0 and pending_off + len(pending) > seg.end)
                or self._paused
                or self._cancelled
            )
            if should_flush:
                ok = await _flush()
                if not ok:
                    if on_abort:
                        await on_abort()
                    break
            if seg.end >= 0 and pending_off > seg.end:
                if on_abort:
                    await on_abort()
                break

        await _flush()

    async def _run_segment_curl(
        self,
        seg: _MutableSegment,
        worker_id: int,
        proxy_url: str | None,
        session: AsyncSession | None = None,
    ) -> None:
        url = self._active_url
        req_headers = dict(self.record.headers)
        w_start = time.monotonic()
        retries = 0
        fallback_session: AsyncSession | None = None
        active_session = session
        try:
            while not self._paused and not self._cancelled:
                cur_pos = seg.cursor
                if seg.end >= 0 and cur_pos > seg.end:
                    break
                hdrs = dict(req_headers)
                send_range = bool(self.record.accept_ranges or len(self._segments) > 1 or cur_pos > 0)
                if send_range:
                    if seg.end >= 0:
                        hdrs["Range"] = f"bytes={cur_pos}-{seg.end}"
                    elif cur_pos > 0:
                        hdrs["Range"] = f"bytes={cur_pos}-"

                try:
                    sess = fallback_session or active_session
                    if sess is None:
                        fallback_session = create_session()
                        sess = fallback_session
                    resp = await sess.get(
                        url,
                        headers=hdrs,
                        proxy=proxy_url,
                        stream=True,
                        allow_redirects=True,
                        timeout=30,
                    )
                    try:
                        if resp.status_code in (400, 403, 405, 416) and send_range and cur_pos == 0 and len(self._segments) == 1:
                            self.record.accept_ranges = False
                            continue
                        if resp.status_code in (401, 403, 410) and self.on_refresh_url:
                            new_url = await self.on_refresh_url(self.record)
                            if new_url and new_url != url:
                                url = new_url
                                self._active_url = new_url
                                self.record.final_url = new_url
                                continue
                        if resp.status_code == 407 or (resp.status_code in (401, 403) and self.tunnel.relay.connected):
                            self.record.tunnel_tier = TunnelTier.BROWSER_VPN_RELAY
                            await self._run_segment_relay(seg, worker_id)
                            return
                        if resp.status_code in (429, 503):
                            self._backoff_until = time.monotonic() + 3.0
                            raise RuntimeError(f"Rate limited HTTP {resp.status_code}")
                        if resp.status_code >= 400:
                            raise RuntimeError(f"HTTP {resp.status_code}")

                        # If server does not support Range on resume, reset to byte 0 cleanly
                        if resp.status_code == 200 and cur_pos > 0:
                            if not self.record.accept_ranges or len(self._segments) == 1:
                                cur_pos = seg.start
                                seg.downloaded = 0
                            else:
                                raise RuntimeError("Server ignored Range header")

                        await self._stream_to_writer(seg, worker_id, w_start, cur_pos, resp.aiter_content())
                        break
                    finally:
                        quit_ev = getattr(resp, "quit_now", None)
                        if quit_ev is not None:
                            quit_ev.set()
                        try:
                            await asyncio.wait_for(resp.aclose(), timeout=2.0)
                        except Exception:
                            st = getattr(resp, "astream_task", None)
                            if st is not None and not st.done():
                                st.cancel()
                except Exception as exc:
                    retries += 1
                    if self._paused or self._cancelled:
                        break
                    if ("timed out" in str(exc).lower() or "(28)" in str(exc)) and fallback_session is None:
                        fallback_session = create_session(ipv4_only=True)
                    if retries >= 3:
                        if self._mirrors:
                            url = self._mirrors.pop(0)
                            self._active_url = url
                            retries = 0
                            continue
                        raise exc
                    await asyncio.sleep(min(2.0, 0.35 * retries))
        finally:
            if fallback_session is not None:
                await fallback_session.close()

    async def _run_segment_relay(self, seg: _MutableSegment, worker_id: int) -> None:
        w_start = time.monotonic()
        cur_pos = seg.cursor
        if seg.end >= 0 and cur_pos > seg.end:
            return
        handle = await self.tunnel.relay.open_stream(
            self._active_url,
            headers=self.record.headers,
            start=cur_pos,
            end=seg.end if seg.end >= 0 else None,
        )
        if handle.status_code >= 400:
            raise RuntimeError(f"Browser relay HTTP {handle.status_code}")
        await self._stream_to_writer(
            seg,
            worker_id,
            w_start,
            cur_pos,
            self.tunnel.relay.iter_stream(handle),
            on_abort=lambda: self.tunnel.relay.close_stream(handle.request_id, abort=True),
        )

    async def _worker_loop(self, worker_id: int, proxy_url: str | None) -> None:
        session: AsyncSession | None = None
        if self.record.tunnel_tier != TunnelTier.BROWSER_VPN_RELAY:
            session = create_session()
        try:
            while not self._paused and not self._cancelled:
                seg = await self._acquire_next_segment(worker_id)
                if seg is None:
                    break
                try:
                    if self.record.tunnel_tier == TunnelTier.BROWSER_VPN_RELAY:
                        await self._run_segment_relay(seg, worker_id)
                    else:
                        await self._run_segment_curl(seg, worker_id, proxy_url, session=session)

                    async with self._seg_lock:
                        if seg.end < 0 or seg.remaining == 0:
                            seg.state = "done"
                        elif self._paused or self._cancelled:
                            seg.state = "pending"
                        else:
                            seg.state = "done" if seg.remaining == 0 else "pending"
                        seg.worker_id = None
                except Exception as exc:
                    async with self._seg_lock:
                        seg.state = "error"
                        seg.worker_id = None
                    raise exc
                finally:
                    self._workers_meta.pop(worker_id, None)
        finally:
            if session is not None:
                await session.close()

    async def run(self) -> DownloadRecord:
        self.record.status = DownloadStatus.PROBING
        await self._emit(force=True)

        try:
            probe: ProbeResult = await self.tunnel.probe(
                self._active_url,
                headers=self.record.headers,
                preferred_tier=self.record.tunnel_tier if self.record.tunnel_tier != TunnelTier.DIRECT else None,
            )
        except Exception as exc:
            self.record.status = DownloadStatus.ERROR
            self.record.error_message = str(exc)
            await self._emit(force=True)
            return self.record

        if self._paused or self._cancelled:
            self.record.status = DownloadStatus.CANCELLED if self._cancelled else DownloadStatus.PAUSED
            await self._emit(force=True)
            return self.record

        if probe.status_code >= 400:
            self.record.status = DownloadStatus.ERROR
            self.record.error_message = f"Remote server returned HTTP {probe.status_code}"
            await self._emit(force=True)
            return self.record

        self._active_url = probe.final_url or self._active_url
        self.record.final_url = self._active_url
        self.record.tunnel_tier = probe.tunnel_tier
        self.record.http_protocol = probe.http_protocol
        self.record.remote_ip = probe.remote_ip
        self.record.accept_ranges = probe.accept_ranges
        if probe.total_bytes > 0:
            self.record.total_bytes = probe.total_bytes
        if not self.record.filename or self.record.filename == "download.bin" or probe.headers.get("content-disposition"):
            new_name = extract_filename_from_headers_or_url(self._active_url, probe.headers)
            if new_name and new_name != "download.bin" and new_name != self.record.filename and not self.record.downloaded_bytes:
                candidate = Path(self.record.save_dir) / new_name
                if candidate.exists():
                    stem, sfx = candidate.stem, candidate.suffix
                    idx = 1
                    while candidate.exists():
                        candidate = candidate.parent / f"{stem} ({idx}){sfx}"
                        idx += 1
                self.record.filename = candidate.name
                self.record.file_path = str(candidate)
        if probe.headers.get("content-type"):
            self.record.mime_type = probe.headers["content-type"].split(";")[0].strip()

        # Check magic bytes from probe first_chunk if available before writing bulk
        if probe.first_chunk and not self._bypass_quarantine:
            verdict = inspect_magic_bytes(probe.first_chunk, self.record.filename, self.record.mime_type)
            verdict.expected_sha256 = self.record.security.expected_sha256
            self.record.security = verdict
            if verdict.is_suspicious:
                self.record.status = DownloadStatus.QUARANTINED
                self.record.error_message = verdict.reason
                await self._emit(force=True)
                return self.record

        # Restore existing segments or initialize fresh work-stealing slices
        self._restore_segments_from_record()
        num_workers = self.record.connections if (self.record.accept_ranges and self.record.total_bytes > 512 * 1024) else 1
        if not self._segments:
            self._build_initial_segments(
                self.record.total_bytes,
                self.record.accept_ranges,
                num_workers,
                stream_priority=True,
            )

        self._writer = OffsetDiskWriter(self.record.file_path, total_size=self.record.total_bytes)
        self.record.status = DownloadStatus.DOWNLOADING
        await self._emit(force=True)

        proxy_url = None
        if self.record.tunnel_tier == TunnelTier.PROXY_PASSTHROUGH:
            proxy_url = await self.tunnel.resolve_proxy_url(self._active_url)

        # Launch full configured worker pool immediately (zero 350ms staggered ramp-up delay)
        initial_workers = min(16, max(1, num_workers))
        active_tasks: list[asyncio.Task[None]] = [
            asyncio.create_task(self._worker_loop(wid, proxy_url)) for wid in range(initial_workers)
        ]

        try:
            results = await asyncio.gather(*active_tasks, return_exceptions=True)
            errors = [r for r in results if isinstance(r, Exception)]
            if errors and not self._paused and not self._cancelled and self.record.status != DownloadStatus.QUARANTINED:
                raise errors[0]

            if self._cancelled:
                self.record.status = DownloadStatus.CANCELLED
            elif self.record.status == DownloadStatus.QUARANTINED:
                pass
            elif self._paused:
                self.record.status = DownloadStatus.PAUSED
            else:
                if self.record.total_bytes <= 0:
                    actual_len = sum(s.downloaded for s in self._segments)
                    self.record.total_bytes = actual_len
                    self._writer.truncate_sync(actual_len)
                self._writer.flush_sync()
                self._writer.close()
                self._writer = None

                # Cryptographic verification
                self.record.status = DownloadStatus.VERIFYING
                await self._emit(force=True)
                hashes = await compute_hashes(self.record.file_path)
                sec = self.record.security
                sec.sha256 = hashes["sha256"]
                sec.md5 = hashes["md5"]
                sec.crc32 = hashes["crc32"]
                if sec.expected_sha256:
                    sec.checksum_match = sec.sha256.lower() == sec.expected_sha256.strip().lower()
                self.record.security = sec
                self.record.speed_bps = 0.0
                self.record.eta_seconds = 0.0
                self.record.progress = 100.0
                if sec.checksum_match is False:
                    sec.is_suspicious = True
                    sec.reason = "SHA-256 checksum mismatch"
                    self.record.security = sec
                    self.record.status = DownloadStatus.QUARANTINED
                    self.record.error_message = "Expected SHA-256 checksum mismatch"
                else:
                    self.record.status = DownloadStatus.COMPLETED
                    self.record.completed_at = time.time()

            await self._emit(force=True)
            return self.record

        except Exception as exc:
            self.record.status = DownloadStatus.ERROR
            self.record.error_message = str(exc)
            self.record.speed_bps = 0.0
            await self._emit(force=True)
            return self.record
        finally:
            if self._writer is not None:
                self._writer.close()
                self._writer = None
