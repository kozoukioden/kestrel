"""Real FFmpeg HLS Zero-Download Video Slicer test."""

from __future__ import annotations

import asyncio
import subprocess
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from core.config import FFMPEG_BIN, FFPROBE_BIN
from core.database import Database
from core.engine.tunnel import AdaptiveTunnelResolver, BrowserRelayHub
from core.engine.video_slicer import inspect_sliceable_source, slice_remote_video


def test_zero_download_hls_video_slicer(tmp_path: Path) -> None:
    asyncio.run(_test_zero_download_hls_video_slicer(tmp_path))


async def _test_zero_download_hls_video_slicer(tmp_path: Path) -> None:
    if not FFMPEG_BIN or not FFPROBE_BIN:
        pytest.skip("FFmpeg / FFprobe required")

    hls_dir = tmp_path / "hls_src"
    hls_dir.mkdir(parents=True, exist_ok=True)
    master_mp4 = tmp_path / "src12s.mp4"

    # Generate real 12-second 320x240 video + audio sine wave
    subprocess.run(
        [
            FFMPEG_BIN,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=12:size=320x240:rate=25",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=12",
            "-c:v",
            "libx264",
            "-g",
            "50",
            "-keyint_min",
            "50",
            "-c:a",
            "aac",
            str(master_mp4),
        ],
        check=True,
        capture_output=True,
    )

    m3u8_path = hls_dir / "playlist.m3u8"
    subprocess.run(
        [
            FFMPEG_BIN,
            "-y",
            "-i",
            str(master_mp4),
            "-c",
            "copy",
            "-hls_time",
            "2",
            "-hls_playlist_type",
            "vod",
            "-hls_segment_filename",
            str(hls_dir / "seg_%03d.ts"),
            str(m3u8_path),
        ],
        check=True,
        capture_output=True,
    )

    ts_requests: list[str] = []

    class CountingHlsHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, directory=str(hls_dir), **kwargs)

        def log_message(self, fmt: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path.endswith(".ts"):
                ts_requests.append(self.path)
            super().do_GET()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), CountingHlsHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        db = Database(tmp_path / "slicer.db")
        tunnel = AdaptiveTunnelResolver(db, BrowserRelayHub())
        url = f"http://127.0.0.1:{port}/playlist.m3u8"

        meta = await inspect_sliceable_source(url, tunnel)
        assert meta["kind"] == "hls"
        assert meta["segment_count"] >= 5

        out_clip = tmp_path / "clip_4_to_8.mp4"
        res = await slice_remote_video(url, 4.0, 8.0, out_clip, tunnel, db)
        assert out_clip.exists()
        assert res["segments_fetched"] < res["segments_total"], "Must fetch only overlapping segments!"
        assert len(ts_requests) == res["segments_fetched"]

        probe = subprocess.run(
            [FFPROBE_BIN, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(out_clip)],
            capture_output=True,
            text=True,
            check=True,
        )
        dur = float(probe.stdout.strip())
        assert 2.5 <= dur <= 5.5, f"Unexpected clipped duration: {dur}"
        db.close()
    finally:
        srv.shutdown()
