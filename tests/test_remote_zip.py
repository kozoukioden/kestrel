"""Real HTTP Range test for Remote ZIP EOCD X-Ray & Selective Entry Extraction."""

from __future__ import annotations

import asyncio
import io
import os
import re
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from core.database import Database
from core.engine.remote_zip import extract_remote_zip_entries, inspect_remote_zip
from core.engine.tunnel import AdaptiveTunnelResolver, BrowserRelayHub


def test_remote_zip_xray_bandwidth_savings(tmp_path: Path) -> None:
    asyncio.run(_test_remote_zip_xray_bandwidth_savings(tmp_path))


async def _test_remote_zip_xray_bandwidth_savings(tmp_path: Path) -> None:
    # Build a ~3 MB ZIP in memory with incompressible binary blob + tiny config JSON
    buf = io.BytesIO()
    secret_json = b'{"kestrel":"xray_verified","version":1}'
    big_blob = os.urandom(3_000_000)
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("assets/huge_model.bin", big_blob)
        zf.writestr("config/settings.json", secret_json)
    zip_bytes = buf.getvalue()
    total_len = len(zip_bytes)

    bytes_served = {"count": 0}

    class RangeHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            rng = self.headers.get("Range")
            if rng:
                m = re.match(r"bytes=(\d+)-(\d*)", rng)
                if m:
                    s = int(m.group(1))
                    e = int(m.group(2)) if m.group(2) else total_len - 1
                    e = min(e, total_len - 1)
                    chunk = zip_bytes[s : e + 1]
                    bytes_served["count"] += len(chunk)
                    self.send_response(206)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {s}-{e}/{total_len}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.end_headers()
                    self.wfile.write(chunk)
                    return
            bytes_served["count"] += total_len
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(total_len))
            self.end_headers()
            self.wfile.write(zip_bytes)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        db = Database(tmp_path / "zip.db")
        tunnel = AdaptiveTunnelResolver(db, BrowserRelayHub())
        url = f"http://127.0.0.1:{port}/bundle.zip"

        meta = await inspect_remote_zip(url, tunnel)
        assert meta.entry_count == 2
        assert any(e.path == "config/settings.json" for e in meta.entries)

        out_dir = tmp_path / "extracted"
        res = await extract_remote_zip_entries(url, ["config/settings.json"], out_dir, tunnel, db)

        extracted_file = out_dir / "config" / "settings.json"
        assert extracted_file.exists()
        assert extracted_file.read_bytes() == secret_json
        assert res["bytes_fetched"] < 150_000, f"Fetched too many bytes: {res['bytes_fetched']}"
        assert res["savings_percent"] > 90.0

        summary = db.get_savings_summary()
        assert summary["total_saved_bytes"] > 2_000_000
        db.close()
    finally:
        srv.shutdown()
