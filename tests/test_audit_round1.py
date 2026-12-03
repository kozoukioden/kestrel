"""Round 1 independent audit verification tests covering streaming probes, split-audio HLS, QR v7+ BCH, BEP-9 magnet peer TCP, queue gating, URL refresh, Mobile Deck XSS, and Open Shadow-DOM attribution."""

from __future__ import annotations

import asyncio
import hashlib
import json
import socket
import struct
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote_plus

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from core.api import create_app
from core.config import FFMPEG_BIN, FFPROBE_BIN
from core.database import Database
from core.engine.manager import DownloadManager
from core.engine.torrent import TorrentSession, bdecode, bencode
from core.engine.tunnel import AdaptiveTunnelResolver, BrowserRelayHub
from core.lan_deck import build_mobile_deck_html, encode_qr_matrix
from core.models import DownloadCreateRequest

EXT_DIST = Path(__file__).resolve().parent.parent / "extension" / "dist"


def test_non_range_probe_caps_body_read(tmp_path: Path) -> None:
    async def _run() -> None:
        state = {"bytes_sent": 0}
        ten_mb = 10 * 1024 * 1024
        chunk = b"X" * 16384

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_HEAD(self) -> None:
                # Force fallback to GET probe by rejecting HEAD
                self.send_response(405)
                self.end_headers()

            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(ten_mb))
                self.end_headers()
                sent = 0
                try:
                    while sent < ten_mb:
                        to_send = min(len(chunk), ten_mb - sent)
                        self.wfile.write(chunk[:to_send])
                        self.wfile.flush()
                        sent += to_send
                        state["bytes_sent"] += to_send
                        time.sleep(0.01)
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
                    pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            db = Database(tmp_path / "probe.db")
            resolver = AdaptiveTunnelResolver(db, BrowserRelayHub())
            probe = await resolver.probe(f"http://127.0.0.1:{port}/huge_no_range.bin")
            assert probe.accept_ranges is False
            assert probe.total_bytes == ten_mb
            assert state["bytes_sent"] < 65536
        finally:
            srv.shutdown()
            srv.server_close()

    asyncio.run(_run())


def test_split_video_audio_hls_master_muxing(tmp_path: Path) -> None:
    if not FFMPEG_BIN or not FFPROBE_BIN:
        pytest.skip("FFmpeg / FFprobe required")

    hls_dir = tmp_path / "hls_split"
    hls_dir.mkdir(parents=True, exist_ok=True)

    # Create separated video-only HLS stream + audio-only HLS stream
    subprocess.run(
        [
            FFMPEG_BIN, "-y",
            "-f", "lavfi", "-i", "testsrc=duration=3:size=320x240:rate=25",
            "-c:v", "libx264", "-t", "3",
            "-hls_time", "2", "-hls_playlist_type", "vod",
            "-hls_segment_filename", str(hls_dir / "v_%03d.ts"),
            str(hls_dir / "video.m3u8"),
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            FFMPEG_BIN, "-y",
            "-f", "lavfi", "-i", "sine=frequency=523:duration=3",
            "-c:a", "aac", "-t", "3",
            "-hls_time", "2", "-hls_playlist_type", "vod",
            "-hls_segment_filename", str(hls_dir / "a_%03d.ts"),
            str(hls_dir / "audio.m3u8"),
        ],
        check=True,
        capture_output=True,
    )
    (hls_dir / "master.m3u8").write_text(
        "#EXTM3U\n"
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="Main",DEFAULT=YES,AUTOSELECT=YES,URI="audio.m3u8"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=320x240,AUDIO="aud"\n'
        "video.m3u8\n",
        encoding="utf-8",
    )

    class HlsHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            rel = self.path.lstrip("/").split("?", 1)[0]
            fpath = hls_dir / rel
            if not fpath.is_file():
                self.send_response(404)
                self.end_headers()
                return
            data = fpath.read_bytes()
            ctype = "application/vnd.apple.mpegurl" if rel.endswith(".m3u8") else "video/mp2t"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), HlsHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    async def _run() -> Path:
        db = Database(tmp_path / "hls.db")
        db.set_setting("default_save_dir", str(tmp_path / "out"))
        db.set_setting("focus_throttle_enabled", "0")
        mgr = DownloadManager(db)
        await mgr.start()
        try:
            rec = await mgr.create_download(
                DownloadCreateRequest(
                    url=f"http://127.0.0.1:{port}/master.m3u8",
                    filename="split_muxed.mp4",
                    source_kind="hls",
                )
            )
            deadline = time.time() + 20.0
            while time.time() < deadline:
                cur = mgr.records.get(rec.id)
                if cur and cur.status.value in {"completed", "error", "quarantined"}:
                    break
                await asyncio.sleep(0.15)
            cur = mgr.records[rec.id]
            assert cur.status.value == "completed", f"Unexpected status={cur.status}: {cur.error_message}"
            return Path(cur.file_path)
        finally:
            await mgr.shutdown()

    try:
        out_mp4 = asyncio.run(_run())
        assert out_mp4.is_file() and out_mp4.stat().st_size > 1000
        probe = subprocess.run(
            [FFPROBE_BIN, "-v", "quiet", "-print_format", "json", "-show_streams", str(out_mp4)],
            check=True,
            capture_output=True,
            text=True,
        )
        streams = json.loads(probe.stdout).get("streams", [])
        codecs = {s.get("codec_type") for s in streams}
        assert "video" in codecs
        assert "audio" in codecs
    finally:
        srv.shutdown()
        srv.server_close()


def test_qr_versions_4_6_and_7plus_bch_opencv() -> None:
    detector = cv2.QRCodeDetector()
    samples = [
        ("v4", "http://192.168.1.44:17920/mobile?t=tok_42_bytes_check", 33),
        ("v6", "http://192.168.1.44:17920/mobile?token=midrange_payload_" + ("A" * 45), 41),
        ("v7", "http://192.168.1.44:17920/mobile?token=" + ("K9X2" * 19), 45),  # 115B -> QR v7 (45x45, cap 122)
        ("v8", "http://192.168.1.44:17920/mobile?token=" + ("Z7Q3" * 24), 49),  # 135B -> QR v8 (49x49, cap 152)
    ]
    for label, payload, min_dim in samples:
        mat = encode_qr_matrix(payload)
        assert len(mat) >= min_dim, f"Expected QR size >= {min_dim} for {label} ({len(payload)}B), got {len(mat)}"
        n = len(mat)
        border = 4
        scale = 6
        img = np.full(((n + border * 2) * scale, (n + border * 2) * scale), 255, dtype=np.uint8)
        for r in range(n):
            for c in range(n):
                if mat[r][c]:
                    y0, x0 = (r + border) * scale, (c + border) * scale
                    img[y0 : y0 + scale, x0 : x0 + scale] = 0
        decoded, _, _ = detector.detectAndDecode(img)
        assert decoded == payload, f"OpenCV failed to decode {label} ({n}x{n}): got {decoded!r}"


def test_bep10_bep9_magnet_metadata_and_piece_download(tmp_path: Path) -> None:
    file_data = b"KESTREL_TORRENT_PAYLOAD_0123456789ABCDEF" * 1024  # ~40 KB
    piece_len = 16384
    pieces_hash = b"".join(
        hashlib.sha1(file_data[i : i + piece_len]).digest()
        for i in range(0, len(file_data), piece_len)
    )
    info_dict = {
        b"length": len(file_data),
        b"name": b"kestrel_payload.bin",
        b"piece length": piece_len,
        b"pieces": pieces_hash,
    }
    raw_info = bencode(info_dict)
    info_hash = hashlib.sha1(raw_info).digest()
    info_hex = info_hash.hex()
    num_pieces = (len(file_data) + piece_len - 1) // piece_len

    async def _run() -> None:
        async def handle_peer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                hs = await reader.readexactly(68)
                assert hs[28:48] == info_hash
                reserved = bytearray(8)
                reserved[5] = 0x10  # BEP-10 Extension Protocol
                peer_id = b"-KS0001-LOCALMOCK000"
                writer.write(b"\x13BitTorrent protocol" + bytes(reserved) + info_hash + peer_id)
                await writer.drain()

                # Send BEP-10 extended handshake advertising ut_metadata = 1
                ext_hs = bencode({b"m": {b"ut_metadata": 1}, b"metadata_size": len(raw_info)})
                msg_ext = b"\x14\x00" + ext_hs
                writer.write(struct.pack(">I", len(msg_ext)) + msg_ext)

                # Send Bitfield (all pieces) + Unchoke
                bf_len = (num_pieces + 7) // 8
                bf = bytearray(bf_len)
                for p in range(num_pieces):
                    bf[p // 8] |= 1 << (7 - (p % 8))
                writer.write(struct.pack(">IB", 1 + len(bf), 5) + bytes(bf))
                writer.write(struct.pack(">IB", 1, 1))
                await writer.drain()

                client_ut_meta_id = 1
                while True:
                    hdr = await reader.read(4)
                    if len(hdr) < 4:
                        break
                    mlen = struct.unpack(">I", hdr)[0]
                    if mlen == 0:
                        continue
                    body = await reader.readexactly(mlen)
                    mid = body[0]
                    if mid == 20 and len(body) >= 2:
                        ext_id = body[1]
                        payload_bytes = body[2:]
                        if ext_id == 0:
                            parsed = bdecode(payload_bytes)
                            if isinstance(parsed, dict):
                                m_map = parsed.get(b"m", {})
                                if isinstance(m_map, dict) and b"ut_metadata" in m_map:
                                    client_ut_meta_id = int(m_map[b"ut_metadata"])
                        elif ext_id == 1:
                            req_meta = bdecode(payload_bytes)
                            if isinstance(req_meta, dict) and int(req_meta.get(b"msg_type", -1)) == 0:
                                meta_piece = int(req_meta.get(b"piece", 0))
                                start = meta_piece * 16384
                                slc = raw_info[start : start + 16384]
                                hdr_b = bencode({b"msg_type": 1, b"piece": meta_piece, b"total_size": len(raw_info)})
                                resp = struct.pack(">BB", 20, client_ut_meta_id) + hdr_b + slc
                                writer.write(struct.pack(">I", len(resp)) + resp)
                                await writer.drain()
                    elif mid == 6 and len(body) == 13:
                        p_idx, begin, length = struct.unpack(">III", body[1:13])
                        offset = p_idx * piece_len + begin
                        blk = file_data[offset : offset + length]
                        resp = struct.pack(">BII", 7, p_idx, begin) + blk
                        writer.write(struct.pack(">I", len(resp)) + resp)
                        await writer.drain()
            except Exception:
                pass
            finally:
                writer.close()

        peer_srv = await asyncio.start_server(handle_peer, "127.0.0.1", 0)
        peer_port = peer_srv.sockets[0].getsockname()[1]

        compact_peers = socket.inet_aton("127.0.0.1") + struct.pack(">H", peer_port)
        tracker_body = bencode({b"interval": 60, b"peers": compact_peers})

        class TrackerHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Length", str(len(tracker_body)))
                self.end_headers()
                self.wfile.write(tracker_body)

        tr_srv = ThreadingHTTPServer(("127.0.0.1", 0), TrackerHandler)
        tr_port = tr_srv.server_address[1]
        tr_thread = threading.Thread(target=tr_srv.serve_forever, daemon=True)
        tr_thread.start()

        try:
            magnet = f"magnet:?xt=urn:btih:{info_hex}&dn=kestrel_payload.bin&tr={quote_plus(f'http://127.0.0.1:{tr_port}/announce')}"
            dl_dir = tmp_path / "torrents"
            sess = TorrentSession(dl_dir, magnet, sequential=True)
            await asyncio.wait_for(sess.start(), timeout=15.0)
            assert sess.status == "completed", f"status={sess.status}, err={sess.error}"
            assert sess.name == "kestrel_payload.bin"
            assert len(sess.completed_pieces) == num_pieces
            out_file = dl_dir / "kestrel_payload.bin"
            assert out_file.is_file()
            assert out_file.read_bytes() == file_data
        finally:
            peer_srv.close()
            await peer_srv.wait_closed()
            tr_srv.shutdown()
            tr_srv.server_close()

    asyncio.run(_run())


def test_queue_concurrency_refresh_url_and_mobile_deck_xss(tmp_path: Path) -> None:
    gate1 = threading.Event()
    payload1 = b"FIRST_SLOT_" * 5000
    payload2 = b"SECOND_SLOT_" * 4000
    payload2_refreshed = b"REFRESHED_URL_" * 4000

    class GateHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_HEAD(self) -> None:
            path = self.path.split("?", 1)[0]
            data = payload1 if path == "/file1.bin" else (payload2_refreshed if path == "/file2_new.bin" else payload2)
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/file1.bin":
                gate1.wait(timeout=8.0)
                data = payload1
            elif path == "/file2_new.bin":
                data = payload2_refreshed
            elif path == "/file2.bin":
                data = payload2
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except OSError:
                pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), GateHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        db = Database(tmp_path / "queue.db")
        db.set_setting("default_save_dir", str(tmp_path / "downloads"))
        db.set_setting("focus_throttle_enabled", "0")
        mgr = DownloadManager(db)
        app = create_app(mgr)

        with TestClient(app) as client:
            r_set = client.post("/api/settings", json={"max_concurrent_downloads": 1})
            assert r_set.status_code == 200

            r1 = client.post("/api/downloads", json={"url": f"http://127.0.0.1:{port}/file1.bin", "max_connections": 1})
            assert r1.status_code == 200
            id1 = r1.json()["id"]

            r2 = client.post("/api/downloads", json={"url": f"http://127.0.0.1:{port}/file2.bin", "max_connections": 1})
            assert r2.status_code == 200
            id2 = r2.json()["id"]

            # Allow brief scheduling tick while file1 blocks on gate1
            time.sleep(0.3)
            st2 = client.get("/api/state").json()
            rec_map = {d["id"]: d for d in st2["downloads"]}
            assert rec_map[id2]["status"] == "queued"

            # Pausing slot 1 frees concurrency slot and automatically dispatches file 2
            gate1.set()
            client.post(f"/api/downloads/{id1}/pause")

            deadline = time.time() + 10.0
            while time.time() < deadline:
                cur = {d["id"]: d for d in client.get("/api/state").json()["downloads"]}
                if cur[id2]["status"] in {"completed", "quarantined"}:
                    break
                time.sleep(0.1)

            cur = {d["id"]: d for d in client.get("/api/state").json()["downloads"]}
            assert cur[id2]["status"] == "completed"

            # Pause file2 and refresh URL to file2_new.bin
            client.post(f"/api/downloads/{id2}/pause")
            r_ref = client.post(
                f"/api/downloads/{id2}/refresh-url",
                json={"new_url": f"http://127.0.0.1:{port}/file2_new.bin"},
            )
            assert r_ref.status_code == 200
            assert r_ref.json()["url"] == f"http://127.0.0.1:{port}/file2_new.bin"

            deadline2 = time.time() + 10.0
            while time.time() < deadline2:
                cur2 = {d["id"]: d for d in client.get("/api/state").json()["downloads"]}
                if cur2[id2]["status"] == "completed":
                    break
                time.sleep(0.1)
            cur2 = {d["id"]: d for d in client.get("/api/state").json()["downloads"]}
            assert cur2[id2]["status"] == "completed"
            assert Path(cur2[id2]["file_path"]).read_bytes() == payload2_refreshed

            # Mobile Deck HTML XSS sanitization check
            html_out = build_mobile_deck_html('tok"</script><script>alert(1)</script>')
            assert "</script><script>alert(1)" not in html_out
            assert "esc(item.filename)" in html_out
            assert "function esc(" in html_out

            # Verify live /mobile endpoint serves sanitized HTML when token is valid
            qr_resp = client.get("/api/mobile/qr").json()
            mob_resp = client.get(f"/mobile?token={qr_resp['token']}")
            assert mob_resp.status_code == 200
            assert "Kestrel LAN Mobile Deck" in mob_resp.text
    finally:
        gate1.set()
        srv.shutdown()
        srv.server_close()


def test_playwright_open_shadow_dom_pinpoint_attribution() -> None:
    page_hook_js = (EXT_DIST / "page_hook.js").read_text(encoding="utf-8")
    overlay_js = (EXT_DIST / "content_overlay.js").read_text(encoding="utf-8")

    html = """<!doctype html>
    <html><body style="margin:0;padding:24px;background:#0E0F11;color:#fff;">
      <article>
        <video id="decoy-video" width="320" height="180" src="https://cdn.example.test/decoy_outer.mp4"></video>
      </article>
      <shreddit-player id="reddit-host" post-id="t3_shadow123" author="shadow_creator" title="Shadow Video"></shreddit-player>
      <script>
        const host = document.getElementById("reddit-host");
        const sr = host.attachShadow({ mode: "open" });
        const inner = document.createElement("div");
        const v = document.createElement("video");
        v.width = 480;
        v.height = 270;
        v.src = "https://cdn.example.test/shadow_target_ONLY.mp4";
        v.poster = "https://cdn.example.test/shadow_thumb.jpg";
        inner.appendChild(v);
        sr.appendChild(inner);
      </script>
    </body></html>"""

    class ShadowHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            data = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), ShadowHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            ctx.add_init_script(page_hook_js)
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{port}/shadow.html", wait_until="domcontentloaded")
            page.evaluate(overlay_js)
            page.evaluate(
                """() => {
                  window.__dispatchedEvents = [];
                  window.addEventListener("kestrel:pinpoint-dispatched", (e) => window.__dispatchedEvents.push(e.detail));
                  window.__KESTREL_OVERLAY_API__.scanVideosNow();
                  const shadowVid = document.getElementById("reddit-host").shadowRoot.querySelector("video");
                  window.__KESTREL_OVERLAY_API__.clickPillForVideo(shadowVid);
                }"""
            )
            dispatched = page.evaluate("() => window.__dispatchedEvents")
            assert len(dispatched) == 1
            media = dispatched[0]["media"]
            assert media["bestUrl"] == "https://cdn.example.test/shadow_target_ONLY.mp4"
            assert "decoy_outer" not in media["bestUrl"]
            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()
