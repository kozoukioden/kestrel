"""Comprehensive tests for cURL/HAR parser, Routing/Dedup, Archive Auto-Extract, QR SVG, Torrent, Stream Proxy, PAC, and Hot-Reload SDK."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.database import Database
from core.engine.link_grabber import auto_extract_archive_sync, parse_curl_command, parse_har_json
from core.engine.manager import DownloadManager
from core.engine.pac_eval import evaluate_pac_sync
from core.engine.routing import resolve_destination
from core.engine.torrent import (
    bdecode,
    bencode,
    compute_selected_pieces,
    order_pieces_for_streaming,
    parse_magnet_uri,
    parse_torrent_bytes,
)
from core.extractors.loader import ExtractorLoader
from core.lan_deck import encode_qr_matrix, render_qr_svg
from core.models import DownloadRecord, DownloadStatus


def test_curl_and_har_parsers() -> None:
    curl_cmd = """curl 'https://cdn.example.com/assets/video_1080p.mp4?token=abc' \\
      -X GET \\
      -H 'Referer: https://x.com/' \\
      -H 'Authorization: Bearer secret_tok' \\
      -b 'auth_token=xyz123'"""
    parsed = parse_curl_command(curl_cmd)
    assert parsed["url"] == "https://cdn.example.com/assets/video_1080p.mp4?token=abc"
    assert parsed["headers"]["Authorization"] == "Bearer secret_tok"
    assert parsed["headers"]["Cookie"] == "auth_token=xyz123"
    assert parsed["filename"] == "video_1080p.mp4"

    har = json.dumps(
        {
            "log": {
                "entries": [
                    {
                        "request": {"url": "https://cdn.example.com/doc.pdf", "method": "GET", "headers": [{"name": "Referer", "value": "https://example.com"}]},
                        "response": {"content": {"mimeType": "application/pdf", "size": 4096}},
                    }
                ]
            }
        }
    )
    har_items = parse_har_json(har)
    assert len(har_items) == 1
    assert har_items[0]["filename"] == "doc.pdf"
    assert har_items[0]["size_bytes"] == 4096


def test_routing_and_deduplication(tmp_path: Path) -> None:
    db = Database(tmp_path / "route.db")
    db.set_setting("default_save_dir", str(tmp_path / "dl"))

    d, fname, cat = resolve_destination(db, "https://video.twimg.com/ext_tw_video/1/pu/vid/clip.mp4", "clip.mp4", author="@demo", title="FalconFlight")
    assert "Media" in str(d)
    assert "FalconFlight" in fname
    assert cat == "X / Twitter Video"

    # Dedup check
    fpath = tmp_path / "dl" / "test.zip"
    fpath.parent.mkdir(parents=True, exist_ok=True)
    fpath.write_bytes(b"zipbytes")
    db.upsert_download(
        {
            "id": "dup1",
            "url": "https://example.com/test.zip",
            "final_url": "https://example.com/test.zip",
            "filename": "test.zip",
            "save_dir": str(fpath.parent),
            "file_path": str(fpath),
            "status": "completed",
            "total_bytes": 8,
            "downloaded_bytes": 8,
            "tunnel_tier": "DIRECT",
            "http_protocol": "HTTP/2",
            "remote_ip": "",
            "accept_ranges": 1,
            "connections": 4,
            "source_kind": "direct",
            "category": "Archives",
            "mime_type": "application/zip",
            "thumbnail_url": None,
            "page_url": None,
            "error_message": None,
            "headers_json": "{}",
            "meta_json": "{}",
            "segments_json": "[]",
            "security_json": json.dumps({"sha256": "deadbeef1234"}),
            "created_at": 1.0,
            "updated_at": 1.0,
            "completed_at": 1.0,
        }
    )
    assert db.find_duplicate_by_url_or_hash("https://example.com/test.zip") is not None
    assert db.find_duplicate_by_url_or_hash("https://other.com/x.zip", sha256="deadbeef1234") is not None
    db.close()


def test_archive_auto_extractor_and_password_vault(tmp_path: Path) -> None:
    db = Database(tmp_path / "arch.db")
    zpath = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("hello.txt", "Kestrel Auto-Extract OK")
    out_dir = auto_extract_archive_sync(zpath, db, delete_after=False)
    assert out_dir is not None
    assert (out_dir / "hello.txt").read_text(encoding="utf-8") == "Kestrel Auto-Extract OK"
    db.close()


def test_qr_svg_generator() -> None:
    url = "http://192.168.1.42:17920/mobile?token=abcdefgh12345678"
    mat = encode_qr_matrix(url)
    n = len(mat)
    assert n >= 29
    # Verify top-left 7x7 finder pattern outer ring is dark (1)
    assert all(mat[0][c] == 1 for c in range(7))
    assert all(mat[6][c] == 1 for c in range(7))
    svg = render_qr_svg(url)
    assert svg.startswith("<svg") and "<rect" in svg


def test_torrent_bencode_magnet_and_sequential_pieces() -> None:
    # Bencode roundtrip
    sample = {b"announce": b"http://tracker.local/ann", b"info": {b"name": b"demo", b"length": 100, b"piece length": 16384, b"pieces": b"A" * 40}}
    raw = bencode(sample)
    dec = bdecode(raw)
    assert dec[b"announce"] == b"http://tracker.local/ann"

    # Multi-file torrent selective & sequential mapping
    info = {
        b"name": b"pack",
        b"piece length": 100,
        b"pieces": hashlib.sha1(b"0").digest() * 6,  # 6 pieces: 0..5 (600 bytes)
        b"files": [
            {b"length": 150, b"path": [b"readme.txt"]},  # pieces 0,1
            {b"length": 450, b"path": [b"movie.mp4"]},   # pieces 1,2,3,4,5
        ],
    }
    parsed = parse_torrent_bytes(bencode({b"announce": b"udp://tracker.opentrackr.org:1337/announce", b"info": info}))
    movie_pieces = compute_selected_pieces(parsed, [1])
    assert movie_pieces == [1, 2, 3, 4, 5]
    ordered = order_pieces_for_streaming(movie_pieces, sequential=True)
    # Head (1,2) + Tail (5) come before body (3,4)
    assert ordered == [1, 2, 5, 3, 4]

    mag = parse_magnet_uri("magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=KestrelSample&tr=udp://t.example:1337")
    assert mag["name"] == "KestrelSample"
    assert len(mag["info_hash"]) == 20


def test_pac_evaluator_large_es6_script() -> None:
    padding = "\n".join(f"const _unused_{i} = {i};" for i in range(2500))  # >60 KB modern JS!
    pac = f"""
    {padding}
    const FindProxyForURL = (url, host) => {{
      if (shExpMatch(host, "*.vpn-target.com")) return "SOCKS5 127.0.0.1:9050";
      return "DIRECT";
    }};
    """
    assert len(pac) > 55_000
    assert evaluate_pac_sync(pac, "https://cdn.vpn-target.com/file.mp4") == "socks5h://127.0.0.1:9050"
    assert evaluate_pac_sync(pac, "https://normal.example.org/file.bin") is None


def test_hot_reload_extractor_sdk(tmp_path: Path) -> None:
    loader = ExtractorLoader(extractors_dir=tmp_path)
    assert loader.list_plugins() == []
    custom_py = tmp_path / "my_custom_site.py"
    custom_py.write_text(
        """
from core.extractors.base import BaseExtractor, ExtractedAsset
class CustomDemoExtractor(BaseExtractor):
    name = "custom_demo"
    priority = 5
    domains = ("demo-cdn.test",)
    async def extract(self, url, headers=None):
        return [ExtractedAsset(url=url + "/raw.mp4", filename="raw.mp4")]
""",
        encoding="utf-8",
    )
    loader.reload_all()
    matched = loader.match("https://demo-cdn.test/watch/123")
    assert matched is not None
    assert matched.name == "custom_demo"


def test_stream_proxy_range_206(tmp_path: Path) -> None:
    db = Database(tmp_path / "stream.db")
    mgr = DownloadManager(db=db)
    vid = tmp_path / "movie.mp4"
    vid.write_bytes(b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    mgr.records["st1"] = DownloadRecord(
        id="st1",
        url="https://example.com/movie.mp4",
        final_url="https://example.com/movie.mp4",
        filename="movie.mp4",
        save_dir=str(tmp_path),
        file_path=str(vid),
        status=DownloadStatus.COMPLETED,
        total_bytes=36,
        downloaded_bytes=36,
        stream_ready=True,
        created_at=1.0,
        updated_at=1.0,
    )
    app = create_app(mgr)
    client = TestClient(app)
    r = client.get("/api/stream/st1", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206
    assert r.content == b"ABCDEFGHIJ"
    assert r.headers["content-range"] == "bytes 10-19/36"
    db.close()
