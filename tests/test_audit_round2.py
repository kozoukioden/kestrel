"""Round 2 independent audit regression tests verifying security boundaries, traversal guards, delete resurrection prevention, SHA-256 quarantine, and plugin error reporting."""

from __future__ import annotations

import hashlib
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient

from core.api import create_app
from core.database import Database
from core.engine.manager import DownloadManager
from core.engine.routing import resolve_destination
from core.engine.torrent import TorrentSession, bencode
from core.extractors.loader import ExtractorLoader


def test_security_origin_cors_redaction_and_rule_sanitization(tmp_path: Path) -> None:
    db = Database(tmp_path / "sec.db")
    db.set_setting("default_save_dir", str(tmp_path / "dl"))
    db.set_setting("virustotal_api_key", "vt_secret_key_999")
    db.add_password("super_secret_zip_pwd", "MyZip")

    mgr = DownloadManager(db)
    app = create_app(mgr)

    with TestClient(app) as client:
        # 1. Cross-site Origin must be rejected with 403
        bad = client.get("/api/state", headers={"Origin": "https://evil.example"})
        assert bad.status_code == 403

        bad_post = client.post(
            "/api/downloads",
            headers={"Origin": "https://evil.example"},
            json={"url": "https://example.com/file.zip"},
        )
        assert bad_post.status_code == 403

        # 2. Loopback Origin succeeds and redacts secrets + masks VT key
        ok = client.get("/api/state", headers={"Origin": "http://127.0.0.1:17920"})
        assert ok.status_code == 200
        snap = ok.json()
        assert snap["settings"]["virustotal_api_key"] == ""
        assert snap["settings"]["virustotal_configured"] == "1"

        # 3. GET /api/rules omits plaintext archive passwords
        rules_resp = client.get("/api/rules").json()
        assert len(rules_resp["passwords"]) == 1
        assert "password" not in rules_resp["passwords"][0]
        assert rules_resp["passwords"][0]["label"] == "MyZip"

        # 4. POST /api/rules without id works (RoutingRule.id defaults to "") and sanitizes target_subdir
        r_save = client.post(
            "/api/rules",
            json={
                "name": "Custom Rule",
                "domain_pattern": "cdn.test",
                "ext_pattern": "*",
                "target_subdir": "../../evil/sub:dir",
                "filename_template": "{filename}",
                "enabled": True,
                "priority": 100,
            },
        )
        assert r_save.status_code == 200
        custom = [r for r in r_save.json()["rules"] if r["name"] == "Custom Rule"]
        assert len(custom) == 1
        assert ".." not in custom[0]["target_subdir"]

        # 5. resolve_destination confines filename and target_subdir even with traversal inputs
        dl_dir = tmp_path / "dl"
        d_dir, d_name, _ = resolve_destination(db, "https://example.com/a", "../../pwn.bat", explicit_save_dir=str(dl_dir))
        assert d_dir == dl_dir.resolve()
        assert d_name == "pwn.bat"

        # 6. Sensitive headers in DownloadRecord snapshot are redacted
        srv, port = _start_simple_server({"/secret.bin": b"OK_SECRET"})
        try:
            r_dl = client.post(
                "/api/downloads",
                json={
                    "url": f"http://127.0.0.1:{port}/secret.bin",
                    "headers": {
                        "Cookie": "session=abc123hidden",
                        "Authorization": "Bearer topsecret_bearer",
                        "X-Custom": "safe_value",
                    },
                },
            )
            assert r_dl.status_code == 200
            time.sleep(0.3)
            st = client.get("/api/state").json()
            dl_entry = next(d for d in st["downloads"] if d["id"] == r_dl.json()["id"])
            assert dl_entry["headers"]["Cookie"].startswith("<redacted ")
            assert dl_entry["headers"]["Authorization"].startswith("<redacted ")
            assert dl_entry["headers"]["X-Custom"] == "safe_value"
        finally:
            srv.shutdown()
            srv.server_close()


def _start_simple_server(payloads: dict[str, bytes], slow_event: threading.Event | None = None) -> tuple[ThreadingHTTPServer, int]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_HEAD(self) -> None:
            data = payloads.get(self.path.split("?", 1)[0])
            if data is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            data = payloads.get(path)
            if data is None:
                self.send_response(404)
                self.end_headers()
                return
            if slow_event is not None:
                slow_event.wait(timeout=5.0)
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except OSError:
                pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, srv.server_address[1]


def test_torrent_safe_target_prevents_path_escape(tmp_path: Path) -> None:
    dl_dir = tmp_path / "torrent_sandbox"
    t_bytes = bencode(
        {
            b"info": {
                b"name": b"../../Windows/System32",
                b"piece length": 16384,
                b"pieces": b"A" * 20,
                b"files": [
                    {b"length": 10, b"path": [b"..", b"..", b"Startup", b"evil.bat"]},
                ],
            }
        }
    )
    t_file = tmp_path / "crafted.torrent"
    t_file.write_bytes(t_bytes)
    sess = TorrentSession(dl_dir, str(t_file))
    safe_out = sess._safe_target(sess.torrent.files[0].path, multi_file=True)
    assert safe_out.resolve().is_relative_to(dl_dir.resolve())
    assert "evil.bat" in safe_out.name


def test_delete_active_download_does_not_resurrect_and_sha256_mismatch_quarantines(tmp_path: Path) -> None:
    gate = threading.Event()
    # Create a real valid ZIP archive so mismatch must skip auto_extract_archives
    zip_buf_path = tmp_path / "src.zip"
    with zipfile.ZipFile(zip_buf_path, "w") as zf:
        zf.writestr("inside.txt", "should not extract on checksum mismatch")
    zip_bytes = zip_buf_path.read_bytes()

    srv, port = _start_simple_server({"/slow.bin": b"SLOW_DATA_" * 1000, "/bundle.zip": zip_bytes}, slow_event=gate)
    try:
        db = Database(tmp_path / "mgr.db")
        db.set_setting("default_save_dir", str(tmp_path / "dl"))
        db.set_setting("focus_throttle_enabled", "0")
        db.set_setting("auto_extract_archives", "1")
        mgr = DownloadManager(db)
        app = create_app(mgr)

        with TestClient(app) as client:
            # 1. Start slow download then delete mid-flight -> must NOT resurrect
            r1 = client.post("/api/downloads", json={"url": f"http://127.0.0.1:{port}/slow.bin"})
            assert r1.status_code == 200
            del_id = r1.json()["id"]
            time.sleep(0.15)
            d_resp = client.delete(f"/api/downloads/{del_id}?delete_file=true")
            assert d_resp.status_code == 200
            gate.set()
            time.sleep(0.35)
            state_ids = {d["id"] for d in client.get("/api/state").json()["downloads"]}
            assert del_id not in state_ids

            # 2. Expected SHA-256 mismatch quarantines and skips archive extraction
            wrong_sha = hashlib.sha256(b"WRONG_EXPECTATION").hexdigest()
            r2 = client.post(
                "/api/downloads",
                json={"url": f"http://127.0.0.1:{port}/bundle.zip", "expected_sha256": wrong_sha},
            )
            assert r2.status_code == 200
            bad_id = r2.json()["id"]
            deadline = time.time() + 8.0
            rec_obj = None
            while time.time() < deadline:
                rec_obj = next(d for d in client.get("/api/state").json()["downloads"] if d["id"] == bad_id)
                if rec_obj["status"] in ("quarantined", "completed", "error"):
                    break
                time.sleep(0.1)
            assert rec_obj is not None
            assert rec_obj["status"] == "quarantined"
            assert rec_obj["security"]["checksum_match"] is False
            extracted_dir = Path(rec_obj["file_path"]).with_suffix("")
            assert not extracted_dir.exists()
    finally:
        gate.set()
        srv.shutdown()
        srv.server_close()


def test_extractor_loader_reports_load_errors(tmp_path: Path) -> None:
    broken_py = tmp_path / "broken_plugin.py"
    broken_py.write_text("def incomplete(:\n", encoding="utf-8")
    loader = ExtractorLoader(extractors_dir=tmp_path)
    plugins = loader.list_plugins()
    assert len(plugins) == 1
    assert plugins[0]["file"] == "broken_plugin.py"
    assert plugins[0]["error"] is not None

    builtin_loader = ExtractorLoader()
    builtin_plugins = builtin_loader.list_plugins()
    assert len(builtin_plugins) >= 4
    errored = [p for p in builtin_plugins if p.get("error")]
    assert errored == [], f"Built-in extractors had load errors: {errored}"


def test_ytdlp_pipeline_routing_progress_and_cancel(tmp_path: Path, monkeypatch) -> None:
    import asyncio
    import core.engine.manager as mgr_mod
    from core.engine.media_studio import DownloadCancelledError

    slow_mode = {"enabled": False, "cancelled": False}

    async def fake_download_multitrack(url: str, dest_path: Path, **kwargs):
        on_prog = kwargs.get("on_progress")
        cancel_ev = kwargs.get("cancel_event")
        if on_prog:
            on_prog(
                {
                    "status": "downloading",
                    "downloaded_bytes": 512,
                    "total_bytes": 1024,
                    "speed_bps": 2048.0,
                    "eta": 1.0,
                }
            )
        if slow_mode["enabled"]:
            for _ in range(60):
                if cancel_ev and cancel_ev.is_set():
                    slow_mode["cancelled"] = True
                    raise DownloadCancelledError("cancelled")
                await asyncio.sleep(0.05)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom")
        return dest_path

    monkeypatch.setattr(mgr_mod, "download_multitrack_media", fake_download_multitrack)

    db = Database(tmp_path / "ytdlp.db")
    db.set_setting("default_save_dir", str(tmp_path / "dl"))
    db.set_setting("focus_throttle_enabled", "0")
    mgr = DownloadManager(db)
    app = create_app(mgr)

    with TestClient(app) as client:
        # (a) Default source_kind="direct" on YouTube URL auto-routes through ytdlp muxing pipeline
        r1 = client.post(
            "/api/downloads",
            json={"url": "https://www.youtube.com/watch?v=sampleVid11", "format_id": "137"},
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["source_kind"] == "ytdlp"
        assert d1["category"] == "Social Media Video"
        assert d1["filename"] == "youtube_sampleVid11.mp4"

        deadline = time.time() + 6.0
        rec1 = d1
        while time.time() < deadline:
            rec1 = next(d for d in client.get("/api/state").json()["downloads"] if d["id"] == d1["id"])
            if rec1["status"] in ("completed", "error"):
                break
            time.sleep(0.05)
        assert rec1["status"] == "completed"
        assert rec1["security"]["sha256"]
        assert Path(rec1["file_path"]).exists()

        # (b) Mid-flight pause signals cancel_event and settles cleanly at paused
        slow_mode["enabled"] = True
        r2 = client.post(
            "/api/downloads",
            json={"url": "https://www.youtube.com/watch?v=abcdefghijk"},
        )
        assert r2.status_code == 200
        d2_id = r2.json()["id"]

        wait_dl = time.time() + 4.0
        while time.time() < wait_dl:
            cur = next(d for d in client.get("/api/state").json()["downloads"] if d["id"] == d2_id)
            if cur["status"] == "downloading":
                break
            time.sleep(0.05)

        p_resp = client.post(f"/api/downloads/{d2_id}/pause")
        assert p_resp.status_code == 200
        time.sleep(0.2)
        final2 = next(d for d in client.get("/api/state").json()["downloads"] if d["id"] == d2_id)
        assert slow_mode["cancelled"] is True
        assert final2["status"] == "paused"


def test_ranged_probe_403_falls_back_to_plain_get_with_cookies(tmp_path: Path) -> None:
    pdf_payload = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n" + (b"SIGNED_PDF_CONTENT_" * 64)
    expected_sha = hashlib.sha256(pdf_payload).hexdigest()

    class StrictAuthPdfHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            # Strict WAF checks: forbid Range header AND require session cookie + referer
            cookie = self.headers.get("Cookie", "")
            ref = self.headers.get("Referer", "")
            has_range = "Range" in self.headers or "range" in self.headers
            if has_range or "session=doc_secret" not in cookie or "docs.example.test" not in ref:
                self.send_response(403)
                self.send_header("Content-Length", "9")
                self.end_headers()
                self.wfile.write(b"Forbidden")
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", 'attachment; filename="thesis.pdf"')
            self.send_header("Content-Length", str(len(pdf_payload)))
            self.end_headers()
            self.wfile.write(pdf_payload)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), StrictAuthPdfHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        db = Database(tmp_path / "strict_pdf.db")
        db.set_setting("default_save_dir", str(tmp_path / "dl"))
        db.set_setting("focus_throttle_enabled", "0")
        mgr = DownloadManager(db)
        app = create_app(mgr)

        with TestClient(app) as client:
            r = client.post(
                "/api/downloads",
                json={
                    "url": f"http://127.0.0.1:{port}/download/thesis.pdf",
                    "cookies": "session=doc_secret",
                    "referer": "https://docs.example.test/project/abc",
                },
            )
            assert r.status_code == 200
            dl_id = r.json()["id"]
            deadline = time.time() + 6.0
            rec_obj = None
            while time.time() < deadline:
                rec_obj = next(d for d in client.get("/api/state").json()["downloads"] if d["id"] == dl_id)
                if rec_obj["status"] in ("completed", "error", "quarantined"):
                    break
                time.sleep(0.05)
            assert rec_obj is not None
            assert rec_obj["status"] == "completed", rec_obj.get("error_message")
            assert rec_obj["security"]["sha256"] == expected_sha
            assert Path(rec_obj["file_path"]).read_bytes() == pdf_payload
    finally:
        srv.shutdown()
        srv.server_close()


def test_embed_unsupported_url_fallback_and_turbo_multitrack(tmp_path: Path, monkeypatch) -> None:
    import asyncio
    import base64
    import re
    import core.engine.manager as mgr_mod
    import core.engine.media_studio as ms_mod

    ts_pkt = b"\x47\x40\x00\x10" + (b"\xff" * 184)
    ts_seg = ts_pkt * 64
    big_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + (b"TURBO_RANGE_" * 100_000)
    big_sha = hashlib.sha256(big_mp4).hexdigest()
    range_requests: list[str] = []

    class EmbedAndTurboHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/e/embed777":
                b64_hls = base64.b64encode(f"http://127.0.0.1:{port}/cdn/index.m3u8".encode()).decode()
                html = f"<html><script>var src='{b64_hls}';</script></html>".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
            elif self.path == "/cdn/index.m3u8":
                m3u = f"#EXTM3U\n#EXTINF:2.0,\nhttp://127.0.0.1:{port}/cdn/seg0.ts\n#EXT-X-ENDLIST\n".encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                self.send_header("Content-Length", str(len(m3u)))
                self.end_headers()
                self.wfile.write(m3u)
            elif self.path == "/cdn/seg0.ts":
                # Simulated disguised PNG prefix around TS payload
                wrapped = b"\x89PNG\r\n\x1a\nFAKEHDR" + ts_seg
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(wrapped)))
                self.end_headers()
                self.wfile.write(wrapped)
            elif self.path == "/turbo.mp4":
                rng = self.headers.get("Range")
                if rng:
                    range_requests.append(rng)
                    m = re.match(r"bytes=(\d+)-(\d*)", rng)
                    if m:
                        s = int(m.group(1))
                        e = int(m.group(2)) if m.group(2) else len(big_mp4) - 1
                        e = min(e, len(big_mp4) - 1)
                        chunk = big_mp4[s : e + 1]
                        self.send_response(206)
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Range", f"bytes {s}-{e}/{len(big_mp4)}")
                        self.send_header("Content-Length", str(len(chunk)))
                        self.end_headers()
                        self.wfile.write(chunk)
                        return
                self.send_response(200)
                self.send_header("Content-Length", str(len(big_mp4)))
                self.end_headers()
                self.wfile.write(big_mp4)
            else:
                self.send_response(404)
                self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), EmbedAndTurboHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        # (a) Embed URL failing yt-dlp falls back via sniff_embed_media_url -> HLS muxing -> completed
        async def failing_ytdlp(*args, **kwargs):
            raise RuntimeError("ERROR: Unsupported URL")

        monkeypatch.setattr(mgr_mod, "download_multitrack_media", failing_ytdlp)

        db = Database(tmp_path / "embed.db")
        db.set_setting("default_save_dir", str(tmp_path / "dl"))
        db.set_setting("focus_throttle_enabled", "0")
        mgr = DownloadManager(db)
        app = create_app(mgr)

        with TestClient(app) as client:
            r = client.post(
                "/api/downloads",
                json={"url": f"http://127.0.0.1:{port}/e/embed777", "source_kind": "ytdlp", "filename": "embed_clip.mp4"},
            )
            assert r.status_code == 200
            dl_id = r.json()["id"]
            deadline = time.time() + 8.0
            rec_obj = None
            while time.time() < deadline:
                rec_obj = next(d for d in client.get("/api/state").json()["downloads"] if d["id"] == dl_id)
                if rec_obj["status"] in ("completed", "error"):
                    break
                time.sleep(0.05)
            assert rec_obj is not None
            assert rec_obj["status"] == "completed", rec_obj.get("error_message")
            assert rec_obj["source_kind"] == "hls"
            assert Path(rec_obj["file_path"]).exists()
            assert len(mgr.active_bg_jobs) == 0

        # (b) Turbo parallel Range multi-connection downloader for direct HTTP tracks
        def fake_extract(*args, **kwargs):
            return {
                "is_live": False,
                "url": f"http://127.0.0.1:{port}/turbo.mp4",
                "protocol": "https",
                "ext": "mp4",
                "vcodec": "avc1",
                "filesize": len(big_mp4),
            }

        monkeypatch.setattr(ms_mod, "_extract_selected_formats_sync", fake_extract)
        prog_ticks: list[dict] = []
        turbo_dest = tmp_path / "turbo_out.mp4"
        out_p = asyncio.run(
            ms_mod._turbo_download_direct_tracks(
                "https://www.youtube.com/watch?v=testTurbo12",
                turbo_dest,
                connections=6,
                on_progress=prog_ticks.append,
            )
        )
        assert out_p is not None and out_p.exists()
        assert hashlib.sha256(out_p.read_bytes()).hexdigest() == big_sha
        assert len(range_requests) >= 3
        assert len(list(tmp_path.glob(".kestrel_part_*"))) == 0
    finally:
        srv.shutdown()
        srv.server_close()


def test_clear_completed_downloads_keeps_active_and_disk_files(tmp_path: Path) -> None:
    from core.models import DownloadRecord, DownloadStatus

    db = Database(tmp_path / "clear.db")
    dl_dir = tmp_path / "dl"
    dl_dir.mkdir(parents=True, exist_ok=True)
    db.set_setting("default_save_dir", str(dl_dir))

    f1 = dl_dir / "done_one.bin"
    f2 = dl_dir / "done_two.mp4"
    f3 = dl_dir / "still_paused.zip"
    f1.write_bytes(b"done-1")
    f2.write_bytes(b"done-2")
    f3.write_bytes(b"paused-3")

    now = time.time()
    records = [
        DownloadRecord(
            id="done_1",
            url="https://example.test/one.bin",
            final_url="https://example.test/one.bin",
            filename="done_one.bin",
            save_dir=str(dl_dir),
            file_path=str(f1),
            status=DownloadStatus.COMPLETED,
            total_bytes=6,
            downloaded_bytes=6,
            progress=100.0,
            created_at=now - 3,
            updated_at=now - 3,
            completed_at=now - 3,
        ),
        DownloadRecord(
            id="done_2",
            url="https://example.test/two.mp4",
            final_url="https://example.test/two.mp4",
            filename="done_two.mp4",
            save_dir=str(dl_dir),
            file_path=str(f2),
            status=DownloadStatus.COMPLETED,
            total_bytes=6,
            downloaded_bytes=6,
            progress=100.0,
            created_at=now - 2,
            updated_at=now - 2,
            completed_at=now - 2,
        ),
        DownloadRecord(
            id="paused_1",
            url="https://example.test/three.zip",
            final_url="https://example.test/three.zip",
            filename="still_paused.zip",
            save_dir=str(dl_dir),
            file_path=str(f3),
            status=DownloadStatus.PAUSED,
            total_bytes=128,
            downloaded_bytes=8,
            progress=6.25,
            created_at=now - 1,
            updated_at=now - 1,
        ),
    ]
    from core.engine.manager import _record_to_db

    for rec in records:
        db.upsert_download(_record_to_db(rec))

    mgr = DownloadManager(db)
    app = create_app(mgr)

    with TestClient(app) as client:
        resp = client.delete("/api/downloads/completed")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "cleared"
        assert body["count"] == 2
        assert set(body["ids"]) == {"done_1", "done_2"}

        remaining = client.get("/api/state").json()["downloads"]
        assert [d["id"] for d in remaining] == ["paused_1"]
        assert db.list_downloads() and [r["id"] for r in db.list_downloads()] == ["paused_1"]
        # Files on disk stay untouched unless delete_files=true is explicitly passed
        assert f1.exists() and f2.exists() and f3.exists()
