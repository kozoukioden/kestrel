"""Real HTTP tests for Work-Stealing, Pause/Resume, Zero-Merge, Throttle, and Magic-Byte Spoof Guard."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from core.database import Database
from core.engine.throttle import TokenBucketThrottle
from core.engine.tunnel import AdaptiveTunnelResolver, BrowserRelayHub
from core.engine.work_stealing import WorkStealingTask
from core.models import DownloadRecord, DownloadStatus, TunnelTier


def _start_range_server(payloads: dict[str, tuple[bytes, str]]) -> tuple[ThreadingHTTPServer, int]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path not in payloads:
                self.send_response(404)
                self.end_headers()
                return
            data, ctype = payloads[path]
            total = len(data)
            rng = self.headers.get("Range")
            if rng:
                m = re.match(r"bytes=(\d+)-(\d*)", rng)
                if m:
                    s = int(m.group(1))
                    e = int(m.group(2)) if m.group(2) else total - 1
                    e = min(e, total - 1)
                    chunk = data[s : e + 1]
                    self.send_response(206)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Range", f"bytes {s}-{e}/{total}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.end_headers()
                    self.wfile.write(chunk)
                    return
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(total))
            self.end_headers()
            self.wfile.write(data)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


def test_work_stealing_zero_merge_and_pause_resume(tmp_path: Path) -> None:
    asyncio.run(_test_work_stealing_zero_merge_and_pause_resume(tmp_path))


async def _test_work_stealing_zero_merge_and_pause_resume(tmp_path: Path) -> None:
    payload = b"KESTREL_DATA_" * 200_000  # ~2.6 MB
    expected_sha = hashlib.sha256(payload).hexdigest()
    srv, port = _start_range_server({"/big.bin": (payload, "application/octet-stream")})

    try:
        db = Database(tmp_path / "test.db")
        relay = BrowserRelayHub()
        tunnel = AdaptiveTunnelResolver(db, relay)
        throttle = TokenBucketThrottle(0)

        out_file = tmp_path / "big.bin"
        rec = DownloadRecord(
            id="ws1",
            url=f"http://127.0.0.1:{port}/big.bin",
            final_url=f"http://127.0.0.1:{port}/big.bin",
            filename="big.bin",
            save_dir=str(tmp_path),
            file_path=str(out_file),
            status=DownloadStatus.QUEUED,
            connections=4,
            created_at=time.time(),
            updated_at=time.time(),
        )

        # Slow down worker 0 artificially so workers 1..3 finish and steal half of worker 0's range!
        async def slow_worker_zero(wid: int) -> None:
            if wid == 0:
                await asyncio.sleep(0.08)

        task = WorkStealingTask(
            rec,
            tunnel,
            throttle,
            min_steal_bytes=64 * 1024,
            worker_chunk_delay_hook=slow_worker_zero,
        )
        res = await task.run()
        assert res.status == DownloadStatus.COMPLETED
        assert res.total_bytes == len(payload)
        assert res.security.sha256 == expected_sha
        assert out_file.read_bytes() == payload
        assert task._steal_count >= 1, f"Expected work stealing to trigger, got {task._steal_count}"

        # Pause & Resume test
        out_file2 = tmp_path / "pause_test.bin"
        rec2 = DownloadRecord(
            id="ws2",
            url=f"http://127.0.0.1:{port}/big.bin",
            final_url=f"http://127.0.0.1:{port}/big.bin",
            filename="pause_test.bin",
            save_dir=str(tmp_path),
            file_path=str(out_file2),
            status=DownloadStatus.QUEUED,
            connections=4,
            created_at=time.time(),
            updated_at=time.time(),
        )

        async def throttle_hook(wid: int) -> None:
            await asyncio.sleep(0.02)

        task2 = WorkStealingTask(rec2, tunnel, throttle, worker_chunk_delay_hook=throttle_hook)
        bg = asyncio.create_task(task2.run())
        await asyncio.sleep(0.15)
        task2.pause()
        paused_res = await bg
        assert paused_res.status == DownloadStatus.PAUSED
        assert 0 < paused_res.downloaded_bytes < len(payload)

        # Resume from exact paused segment offsets
        task2_resumed = WorkStealingTask(paused_res, tunnel, throttle)
        done_res = await task2_resumed.run()
        assert done_res.status == DownloadStatus.COMPLETED
        assert done_res.security.sha256 == expected_sha
        assert out_file2.read_bytes() == payload
        db.close()
    finally:
        srv.shutdown()


def test_magic_byte_spoof_quarantine(tmp_path: Path) -> None:
    asyncio.run(_test_magic_byte_spoof_quarantine(tmp_path))


async def _test_magic_byte_spoof_quarantine(tmp_path: Path) -> None:
    # Real PE/MZ executable disguised as invoice.pdf
    spoofed_exe = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff" + b"\x00" * 4096
    srv, port = _start_range_server({"/invoice.pdf": (spoofed_exe, "application/pdf")})

    try:
        db = Database(tmp_path / "sec.db")
        tunnel = AdaptiveTunnelResolver(db, BrowserRelayHub())
        rec = DownloadRecord(
            id="sec1",
            url=f"http://127.0.0.1:{port}/invoice.pdf",
            final_url=f"http://127.0.0.1:{port}/invoice.pdf",
            filename="invoice.pdf",
            save_dir=str(tmp_path),
            file_path=str(tmp_path / "invoice.pdf"),
            status=DownloadStatus.QUEUED,
            connections=2,
            created_at=time.time(),
            updated_at=time.time(),
        )
        task = WorkStealingTask(rec, tunnel, TokenBucketThrottle(0))
        res = await task.run()
        assert res.status == DownloadStatus.QUARANTINED
        assert res.security.is_suspicious is True
        assert res.security.detected_type == "pe_executable"
        db.close()
    finally:
        srv.shutdown()
