"""End-to-end Binary WebSocket Browser VPN Relay test (simulating Chrome MV3 offscreen_relay.ts)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import uvicorn
import websockets

from core.api import create_app
from core.database import Database
from core.engine.manager import DownloadManager
from core.engine.throttle import TokenBucketThrottle
from core.engine.work_stealing import WorkStealingTask
from core.models import DownloadRecord, DownloadStatus, ProxySyncPayload, TunnelTier


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_browser_vpn_binary_relay_end_to_end(tmp_path: Path) -> None:
    asyncio.run(_test_browser_vpn_binary_relay_end_to_end(tmp_path))


async def _test_browser_vpn_binary_relay_end_to_end(tmp_path: Path) -> None:
    secret_payload = b"VPN_RELAY_ENCRYPTED_TUNNEL_BYTES_" * 40_000  # ~1.32 MB
    expected_sha = hashlib.sha256(secret_payload).hexdigest()

    # Upstream resource behind simulated "407 proxy / browser-only VPN" (local HTTP server only accessed by relay client)
    class UpstreamHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            rng = self.headers.get("Range")
            total = len(secret_payload)
            if rng:
                m = re.match(r"bytes=(\d+)-(\d*)", rng)
                if m:
                    s = int(m.group(1))
                    e = min(total - 1, int(m.group(2)) if m.group(2) else total - 1)
                    chunk = secret_payload[s : e + 1]
                    self.send_response(206)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {s}-{e}/{total}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.end_headers()
                    self.wfile.write(chunk)
                    return
            self.send_response(200)
            self.send_header("Content-Length", str(total))
            self.end_headers()
            self.wfile.write(secret_payload)

    up_srv = ThreadingHTTPServer(("127.0.0.1", 0), UpstreamHandler)
    up_port = up_srv.server_address[1]
    threading.Thread(target=up_srv.serve_forever, daemon=True).start()

    db = Database(tmp_path / "relay.db")
    mgr = DownloadManager(db=db)
    app = create_app(mgr)
    api_port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=api_port, log_level="error")
    server = uvicorn.Server(config)
    srv_task = asyncio.create_task(server.serve())

    try:
        # Wait until FastAPI starts
        for _ in range(40):
            if server.started:
                break
            await asyncio.sleep(0.05)

        # Simulate Chrome VPN extension controlling browser proxy
        mgr.tunnel.update_proxy_state(
            ProxySyncPayload(
                mode="vpn_extension",
                vpn_extension_detected=True,
                extension_names=["Urban VPN Proxy"],
            )
        )

        # Connect simulated offscreen_relay.ts WebSocket client
        async def run_sim_relay() -> None:
            from curl_cffi.requests import AsyncSession

            async with websockets.connect(f"ws://127.0.0.1:{api_port}/ws/relay") as ws:
                await ws.send(json.dumps({"type": "HELLO", "version": "1.0.0"}))

                async def _serve_fetch(msg: dict[str, object]) -> None:
                    req_id = str(msg["requestId"])
                    url = str(msg["url"])
                    hdrs = dict(msg.get("headers") or {})
                    async with AsyncSession() as sess:
                        r = await sess.get(url, headers=hdrs)
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "RELAY_META",
                                    "requestId": req_id,
                                    "status": r.status_code,
                                    "headers": {k.lower(): v for k, v in r.headers.items()},
                                }
                            )
                        )
                        data = r.content
                        off = 0
                        chunk_sz = 65536
                        while off < len(data):
                            part = data[off : off + chunk_sz]
                            meta_b = json.dumps({"requestId": req_id, "offset": off}).encode("utf-8")
                            frame = struct.pack(">I", len(meta_b)) + meta_b + part
                            await ws.send(frame)
                            off += len(part)
                        await ws.send(json.dumps({"type": "RELAY_END", "requestId": req_id}))

                try:
                    async for raw in ws:
                        if isinstance(raw, str):
                            msg = json.loads(raw)
                            if msg.get("type") == "RELAY_FETCH":
                                asyncio.create_task(_serve_fetch(msg))
                except asyncio.CancelledError:
                    pass

        relay_client_task = asyncio.create_task(run_sim_relay())
        for _ in range(40):
            if mgr.relay.connected:
                break
            await asyncio.sleep(0.05)
        assert mgr.relay.connected is True

        out_path = tmp_path / "vpn_protected.bin"
        rec = DownloadRecord(
            id="vpn1",
            url=f"http://127.0.0.1:{up_port}/secret.bin",
            final_url=f"http://127.0.0.1:{up_port}/secret.bin",
            filename="vpn_protected.bin",
            save_dir=str(tmp_path),
            file_path=str(out_path),
            status=DownloadStatus.QUEUED,
            connections=4,
            created_at=time.time(),
            updated_at=time.time(),
        )
        task = WorkStealingTask(rec, mgr.tunnel, TokenBucketThrottle(0))
        done = await task.run()
        assert done.status == DownloadStatus.COMPLETED
        assert done.tunnel_tier == TunnelTier.BROWSER_VPN_RELAY
        assert done.security.sha256 == expected_sha
        assert out_path.read_bytes() == secret_payload
        assert mgr.relay.total_relayed_bytes >= len(secret_payload)

        relay_client_task.cancel()
        try:
            await relay_client_task
        except asyncio.CancelledError:
            pass
    finally:
        server.should_exit = True
        await srv_task
        up_srv.shutdown()
