"""Media Studio: in-process yt-dlp track matrix, SponsorBlock segment cutter, multi-track FFmpeg muxer, and Podcast mastering."""

from __future__ import annotations

import asyncio
import base64
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

from curl_cffi.requests import AsyncSession
import yt_dlp

from core.config import FFMPEG_BIN
from core.engine.disk_writer import OffsetDiskWriter
from core.engine.tunnel import create_session
from core.models import MediaProbeResponse, MediaTrack


class DownloadCancelledError(Exception):
    """Raised cleanly when user pauses or deletes an active yt-dlp job."""


def _is_youtube_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")


def _extract_yt_id(url: str) -> str | None:
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", url)
    return m.group(1) if m else None


async def fetch_sponsorblock_segments(video_id: str) -> list[dict[str, Any]]:
    if not video_id:
        return []
    cats = '["sponsor","selfpromo","interaction","intro","outro"]'
    api_url = f"https://sponsor.ajay.app/api/skipSegments?videoID={video_id}&categories={cats}"
    try:
        async with AsyncSession(impersonate="chrome131") as session:
            r = await session.get(api_url, timeout=8)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list):
                    return [
                        {
                            "category": item.get("category", "sponsor"),
                            "start": float(item["segment"][0]),
                            "end": float(item["segment"][1]),
                        }
                        for item in data
                        if isinstance(item, dict) and len(item.get("segment", [])) == 2
                    ]
    except Exception:
        pass
    return []


def _probe_ytdlp_sync(url: str, headers: dict[str, str] | None = None, proxy: str | None = None) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "extract_flat": False,
        "remote_components": ["ejs:github"],
    }
    if FFMPEG_BIN:
        opts["ffmpeg_location"] = str(Path(FFMPEG_BIN).parent)
    if headers and not _is_youtube_url(url):
        opts["http_headers"] = headers
    if proxy:
        opts["proxy"] = proxy
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        return ydl.sanitize_info(info)


async def probe_media_tracks(
    url: str,
    headers: dict[str, str] | None = None,
    proxy: str | None = None,
    include_sponsorblock: bool = True,
) -> MediaProbeResponse:
    info = await asyncio.to_thread(_probe_ytdlp_sync, url, headers, proxy)
    formats = info.get("formats") or []
    video_tracks: list[MediaTrack] = []
    audio_tracks: list[MediaTrack] = []

    for f in formats:
        ext = str(f.get("ext", "mp4"))
        if ext == "mhtml":
            continue
        vcodec = f.get("vcodec") or "none"
        acodec = f.get("acodec") or "none"
        if vcodec == "none" and acodec == "none":
            continue
        if vcodec == "images":
            continue
        has_v = vcodec != "none"
        has_a = acodec != "none"
        height = f.get("height")
        res = f"{f.get('width', '?')}x{height}" if height else (f.get("resolution") or None)
        track = MediaTrack(
            format_id=str(f.get("format_id", "")),
            ext=ext,
            resolution=res,
            fps=f.get("fps"),
            vcodec=None if vcodec == "none" else vcodec,
            acodec=None if acodec == "none" else acodec,
            language=f.get("language"),
            filesize=f.get("filesize") or f.get("filesize_approx"),
            tbr=f.get("tbr"),
            url=f.get("url"),
            is_audio=has_a and not has_v,
            is_video=has_v,
        )
        if has_v:
            video_tracks.append(track)
        elif has_a:
            audio_tracks.append(track)

    video_tracks.sort(
        key=lambda t: (
            int((t.resolution or "0x0").split("x")[-1]) if t.resolution and "x" in t.resolution and t.resolution.split("x")[-1].isdigit() else 0,
            1 if (t.ext == "mp4") else 0,
            t.tbr or 0,
        ),
        reverse=True,
    )
    audio_tracks.sort(key=lambda t: t.tbr or 0, reverse=True)

    sb: list[dict[str, Any]] = []
    if include_sponsorblock:
        vid = _extract_yt_id(url) or info.get("id")
        if vid and "youtube" in (info.get("extractor_key") or "").lower():
            sb = await fetch_sponsorblock_segments(str(vid))

    return MediaProbeResponse(
        url=url,
        title=str(info.get("title") or "Untitled Media"),
        uploader=info.get("uploader") or info.get("channel"),
        duration=info.get("duration"),
        thumbnail=info.get("thumbnail"),
        extractor=str(info.get("extractor_key") or info.get("extractor") or "generic"),
        is_live=bool(info.get("is_live")),
        chapters=info.get("chapters") or [],
        subtitles={k: v for k, v in (info.get("subtitles") or {}).items()},
        video_tracks=video_tracks,
        audio_tracks=audio_tracks,
        sponsorblock_segments=sb,
    )


def convert_or_master_sync(
    input_path: Path,
    mode: str,
    title: str = "",
    uploader: str = "",
    sponsor_segments: list[dict[str, Any]] | None = None,
) -> Path:
    """Apply lossless/clean FFmpeg conversions: mp4, mkv, mp3, flac, opus, gif, podcast, or SponsorBlock strip."""
    if not FFMPEG_BIN:
        raise RuntimeError("FFmpeg binary not found")

    mode_l = mode.lower()
    out_ext = {
        "mp4": ".mp4",
        "mkv": ".mkv",
        "mp3": ".mp3",
        "flac": ".flac",
        "opus": ".opus",
        "gif": ".gif",
        "podcast": ".m4b",
    }.get(mode_l, ".mp4")

    out_path = input_path.with_name(f"{input_path.stem}.{mode_l}{out_ext}" if input_path.suffix.lower() == out_ext else f"{input_path.stem}{out_ext}")
    if out_path == input_path:
        out_path = input_path.with_name(f"{input_path.stem}_processed{out_ext}")

    # SponsorBlock segment removal via keep-intervals concat
    src_for_mode = input_path
    tmp_sb: Path | None = None
    if sponsor_segments:
        # Sort and merge skip intervals
        skips = sorted([(float(s["start"]), float(s["end"])) for s in sponsor_segments if float(s["end"]) > float(s["start"])])
        if skips:
            tmp_dir = Path(tempfile.mkdtemp(prefix="kestrel_sb_"))
            try:
                # Build filter_complex trim/concat or pass through if video duration unknown
                parts: list[Path] = []
                cur = 0.0
                for idx, (s0, s1) in enumerate(skips):
                    if s0 - cur > 0.25:
                        p = tmp_dir / f"keep_{idx}.ts"
                        subprocess.run(
                            [FFMPEG_BIN, "-y", "-ss", f"{cur:.3f}", "-to", f"{s0:.3f}", "-i", str(input_path), "-c", "copy", str(p)],
                            capture_output=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
                        if p.exists() and p.stat().st_size > 0:
                            parts.append(p)
                    cur = max(cur, s1)
                tail_p = tmp_dir / "keep_tail.ts"
                subprocess.run(
                    [FFMPEG_BIN, "-y", "-ss", f"{cur:.3f}", "-i", str(input_path), "-c", "copy", str(tail_p)],
                    capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if tail_p.exists() and tail_p.stat().st_size > 0:
                    parts.append(tail_p)
                if parts:
                    list_txt = tmp_dir / "list.txt"
                    list_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in parts), encoding="utf-8")
                    tmp_sb = input_path.with_name(f"{input_path.stem}_nosponsor.mp4")
                    subprocess.run(
                        [FFMPEG_BIN, "-y", "-f", "concat", "-safe", "0", "-i", str(list_txt), "-c", "copy", str(tmp_sb)],
                        capture_output=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if tmp_sb.exists() and tmp_sb.stat().st_size > 0:
                        src_for_mode = tmp_sb
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)

    cmd = [FFMPEG_BIN, "-y", "-i", str(src_for_mode)]
    if mode_l == "mp3":
        cmd += ["-vn", "-c:a", "libmp3lame", "-b:a", "320k"]
    elif mode_l == "flac":
        cmd += ["-vn", "-c:a", "flac"]
    elif mode_l == "opus":
        cmd += ["-vn", "-c:a", "libopus", "-b:a", "160k"]
    elif mode_l == "podcast":
        cmd += [
            "-vn",
            "-af",
            "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-metadata",
            f"title={title or input_path.stem}",
            "-metadata",
            f"artist={uploader or 'Kestrel Media Studio'}",
        ]
    elif mode_l == "gif":
        cmd += ["-vf", "fps=15,scale=640:-1:flags=lanczos", "-loop", "0"]
    elif mode_l in ("mp4", "mkv"):
        cmd += ["-c", "copy"]
        if mode_l == "mp4":
            cmd += ["-movflags", "+faststart"]

    cmd.append(str(out_path))
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if tmp_sb and tmp_sb.exists() and out_path != tmp_sb:
        tmp_sb.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg {mode_l} conversion failed: {proc.stderr[-300:]}")
    return out_path


async def convert_or_master(
    input_path: Path,
    mode: str,
    title: str = "",
    uploader: str = "",
    sponsor_segments: list[dict[str, Any]] | None = None,
) -> Path:
    return await asyncio.to_thread(convert_or_master_sync, input_path, mode, title, uploader, sponsor_segments)


def _download_multitrack_sync(
    url: str,
    dest_path: Path,
    video_format_id: str | None = None,
    audio_format_ids: list[str] | None = None,
    subtitle_langs: list[str] | None = None,
    headers: dict[str, str] | None = None,
    proxy: str | None = None,
    connections: int = 8,
    audio_only: bool = False,
    cancel_event: threading.Event | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> Path:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    a_fmts = [a for a in (audio_format_ids or []) if a]
    v_fmt = (video_format_id or "").strip()
    if audio_only:
        fmt_spec = "bestaudio/best"
    elif a_fmts:
        fmt_spec = f"{v_fmt or 'bestvideo'}+" + "+".join(a_fmts)
    elif v_fmt:
        if any(ch in v_fmt for ch in ("+", "[", "/")):
            fmt_spec = v_fmt
        else:
            fmt_spec = f"{v_fmt}+bestaudio[ext=m4a]/{v_fmt}+bestaudio/{v_fmt}/best"
    else:
        fmt_spec = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"

    merge_fmt = "mkv" if (len(a_fmts) > 1 or subtitle_langs) else "mp4"
    out_tpl = str(dest_path.with_suffix(".%(ext)s"))

    def _prog_hook(d: dict[str, Any]) -> None:
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelledError("Transfer cancelled")
        if on_progress:
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            speed = d.get("speed") or 0.0
            eta = d.get("eta")
            on_progress(
                {
                    "status": d.get("status", "downloading"),
                    "downloaded_bytes": int(downloaded),
                    "total_bytes": int(total),
                    "speed_bps": float(speed),
                    "eta": float(eta) if eta is not None else None,
                }
            )

    def _pp_hook(d: dict[str, Any]) -> None:
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelledError("Transfer cancelled")
        if on_progress and d.get("status") == "started":
            on_progress({"status": "merging"})

    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": fmt_spec,
        "outtmpl": out_tpl,
        "remote_components": ["ejs:github"],
        "concurrent_fragment_downloads": min(16, max(8, int(connections or 12))),
        "http_chunk_size": 10 * 1024 * 1024,
        "buffersize": 262144,
        "progress_hooks": [_prog_hook],
        "postprocessor_hooks": [_pp_hook],
    }
    if not audio_only:
        opts["merge_output_format"] = merge_fmt
        opts["allow_multiple_audio_streams"] = len(a_fmts) > 1
    if FFMPEG_BIN:
        opts["ffmpeg_location"] = str(Path(FFMPEG_BIN).parent)
    if subtitle_langs:
        opts["writesubtitles"] = True
        opts["subtitleslangs"] = subtitle_langs
        opts["embedsubtitles"] = True
    if headers and not _is_youtube_url(url):
        opts["http_headers"] = headers
    if proxy:
        opts["proxy"] = proxy

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        final_file = ydl.prepare_filename(info)

    if cancel_event and cancel_event.is_set():
        raise DownloadCancelledError("Transfer cancelled")

    if not audio_only:
        cand = Path(final_file).with_suffix("." + merge_fmt)
        if cand.exists():
            return cand
    if Path(final_file).exists():
        return Path(final_file)
    ignored_exts = {".vtt", ".srt", ".ass", ".ssa", ".jpg", ".jpeg", ".png", ".webp", ".part", ".ytdl"}
    for p in dest_path.parent.glob(f"{dest_path.stem}.*"):
        if p.is_file() and p.suffix.lower() not in ignored_exts:
            return p
    return dest_path


def _build_format_spec(
    video_format_id: str | None = None,
    audio_format_ids: list[str] | None = None,
    audio_only: bool = False,
) -> tuple[str, list[str], str]:
    a_fmts = [a for a in (audio_format_ids or []) if a]
    v_fmt = (video_format_id or "").strip()
    if audio_only:
        fmt_spec = "bestaudio/best"
    elif a_fmts:
        fmt_spec = f"{v_fmt or 'bestvideo'}+" + "+".join(a_fmts)
    elif v_fmt:
        if any(ch in v_fmt for ch in ("+", "[", "/")):
            fmt_spec = v_fmt
        else:
            fmt_spec = f"{v_fmt}+bestaudio[ext=m4a]/{v_fmt}+bestaudio/{v_fmt}/best"
    else:
        fmt_spec = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
    merge_fmt = "mkv" if (len(a_fmts) > 1) else "mp4"
    return fmt_spec, a_fmts, merge_fmt


def _extract_selected_formats_sync(
    url: str,
    fmt_spec: str,
    headers: dict[str, str] | None = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "format": fmt_spec,
        "remote_components": ["ejs:github"],
    }
    if FFMPEG_BIN:
        opts["ffmpeg_location"] = str(Path(FFMPEG_BIN).parent)
    if headers and not _is_youtube_url(url):
        opts["http_headers"] = headers
    if proxy:
        opts["proxy"] = proxy
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        return ydl.sanitize_info(info)


async def _probe_exact_track_range(
    session: AsyncSession,
    track_url: str,
    hdrs: dict[str, str],
    proxy: str | None,
) -> tuple[int, bytes] | None:
    """Verify HTTP Range 206 support and exact byte size before spawning multi-connection workers."""
    rh = dict(hdrs)
    rh["Range"] = "bytes=0-0"
    resp = await session.get(track_url, headers=rh, proxy=proxy, allow_redirects=True, timeout=15)
    if resp.status_code != 206:
        return None
    cr = {k.lower(): v for k, v in resp.headers.items()}.get("content-range", "")
    if "/" not in cr:
        return None
    tail = cr.split("/")[-1].strip()
    if not tail.isdigit():
        return None
    return int(tail), bytes(resp.content)


async def _turbo_download_single_track(
    track: dict[str, Any],
    part_path: Path,
    extra_headers: dict[str, str] | None,
    proxy: str | None,
    workers: int,
    cancel_event: threading.Event | None,
    on_bytes: Callable[[int], None],
    is_yt: bool,
) -> bool:
    t_url = str(track.get("url") or "")
    t_hdrs = dict(track.get("http_headers") or {})
    if extra_headers and not is_yt:
        t_hdrs.update(extra_headers)
    ipv4_only = "googlevideo.com" in t_url.lower()

    probe_res: tuple[int, bytes] | None = None
    async with create_session(ipv4_only=ipv4_only) as probe_sess:
        try:
            probe_res = await _probe_exact_track_range(probe_sess, t_url, t_hdrs, proxy)
        except Exception:
            if not ipv4_only:
                async with create_session(ipv4_only=True) as retry_sess:
                    probe_res = await _probe_exact_track_range(retry_sess, t_url, t_hdrs, proxy)
                    ipv4_only = True
    if not probe_res:
        return False

    exact_size, byte0 = probe_res
    if exact_size < 512 * 1024:
        return False

    writer = OffsetDiskWriter(part_path, total_size=exact_size)
    try:
        if byte0:
            await writer.write_at(0, byte0)
            on_bytes(len(byte0))

        start_pos = len(byte0)
        rem = exact_size - start_pos
        if rem <= 0:
            writer.flush_sync()
            return True

        eff_workers = min(14, max(1, workers))
        slice_size = max(512 * 1024, min(4 * 1024 * 1024, (rem + eff_workers - 1) // eff_workers))
        queue: asyncio.Queue[tuple[int, int]] = asyncio.Queue()
        cur = start_pos
        while cur < exact_size:
            end = min(exact_size - 1, cur + slice_size - 1)
            queue.put_nowait((cur, end))
            cur = end + 1

        async def _worker() -> None:
            async with create_session(ipv4_only=ipv4_only) as sess:
                while not queue.empty():
                    if cancel_event and cancel_event.is_set():
                        raise DownloadCancelledError("Transfer cancelled")
                    try:
                        s_off, e_off = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    cur_off = s_off
                    for attempt in range(3):
                        if cancel_event and cancel_event.is_set():
                            raise DownloadCancelledError("Transfer cancelled")
                        rh = dict(t_hdrs)
                        rh["Range"] = f"bytes={cur_off}-{e_off}"
                        try:
                            resp = await sess.get(t_url, headers=rh, proxy=proxy, stream=True, allow_redirects=True, timeout=25)
                            try:
                                if resp.status_code >= 400:
                                    raise RuntimeError(f"HTTP {resp.status_code}")
                                buf = bytearray()
                                async for chunk in resp.aiter_content():
                                    if cancel_event and cancel_event.is_set():
                                        raise DownloadCancelledError("Transfer cancelled")
                                    if not chunk:
                                        continue
                                    buf.extend(chunk)
                                    if len(buf) >= 524_288:
                                        data = bytes(buf)
                                        buf.clear()
                                        await writer.write_at(cur_off, data)
                                        cur_off += len(data)
                                        on_bytes(len(data))
                                if buf:
                                    data = bytes(buf)
                                    buf.clear()
                                    await writer.write_at(cur_off, data)
                                    cur_off += len(data)
                                    on_bytes(len(data))
                            finally:
                                qev = getattr(resp, "quit_now", None)
                                if qev is not None:
                                    qev.set()
                                try:
                                    await asyncio.wait_for(resp.aclose(), timeout=2.0)
                                except Exception:
                                    st = getattr(resp, "astream_task", None)
                                    if st is not None and not st.done():
                                        st.cancel()
                            if cur_off > e_off:
                                break
                        except DownloadCancelledError:
                            raise
                        except Exception:
                            if attempt == 2:
                                raise
                            await asyncio.sleep(0.3 * (attempt + 1))

        await asyncio.gather(*(_worker() for _ in range(min(eff_workers, queue.qsize()))))
        writer.flush_sync()
        return True
    finally:
        writer.close()


async def _turbo_download_direct_tracks(
    url: str,
    dest_path: Path,
    video_format_id: str | None = None,
    audio_format_ids: list[str] | None = None,
    subtitle_langs: list[str] | None = None,
    headers: dict[str, str] | None = None,
    proxy: str | None = None,
    connections: int = 12,
    audio_only: bool = False,
    cancel_event: threading.Event | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> Path | None:
    """High-speed concurrent multi-connection HTTP Range downloader + FFmpeg lossless mux for yt-dlp direct streams."""
    if subtitle_langs:
        return None
    fmt_spec, a_fmts, base_merge_fmt = _build_format_spec(video_format_id, audio_format_ids, audio_only)
    info = await asyncio.to_thread(_extract_selected_formats_sync, url, fmt_spec, headers, proxy)
    if not info or info.get("is_live"):
        return None

    tracks: list[dict[str, Any]] = list(info.get("requested_formats") or [])
    if not tracks and info.get("url"):
        tracks = [info]
    if not tracks or len(tracks) > 4:
        return None
    if len(tracks) > 1 and not FFMPEG_BIN:
        return None

    for t in tracks:
        t_url = str(t.get("url") or "")
        proto = str(t.get("protocol") or "")
        sz = int(t.get("filesize") or t.get("filesize_approx") or 0)
        if proto not in ("https", "http") or not t_url or ".m3u8" in t_url or ".mpd" in t_url or sz < 512 * 1024:
            return None

    total_est = sum(int(t.get("filesize") or t.get("filesize_approx") or 0) for t in tracks)
    dl_acc = [0]
    t0 = time.monotonic()
    last_emit = [0.0]

    def _on_bytes(delta: int) -> None:
        dl_acc[0] += delta
        if not on_progress:
            return
        now = time.monotonic()
        if now - last_emit[0] < 0.25:
            return
        last_emit[0] = now
        elapsed = max(0.05, now - t0)
        spd = dl_acc[0] / elapsed
        eta = ((total_est - dl_acc[0]) / spd) if (total_est > dl_acc[0] and spd > 1.0) else None
        on_progress(
            {
                "status": "downloading",
                "downloaded_bytes": dl_acc[0],
                "total_bytes": max(total_est, dl_acc[0]),
                "speed_bps": spd,
                "eta": eta,
            }
        )

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    uid = uuid.uuid4().hex[:8]
    part_paths: list[Path] = []
    is_yt = _is_youtube_url(url)
    try:
        tasks = []
        for idx, t in enumerate(tracks):
            t_ext = str(t.get("ext") or "bin")
            p = dest_path.parent / f".kestrel_part_{uid}_{idx}.{t_ext}"
            part_paths.append(p)
            is_video_t = (t.get("vcodec") or "none") != "none"
            w_cnt = min(14, max(6, int(connections or 12))) if is_video_t else min(6, max(3, (connections or 12) // 2))
            tasks.append(_turbo_download_single_track(t, p, headers, proxy, w_cnt, cancel_event, _on_bytes, is_yt))

        results = await asyncio.gather(*tasks)
        if not all(results):
            return None

        if cancel_event and cancel_event.is_set():
            raise DownloadCancelledError("Transfer cancelled")

        merge_fmt = "mkv" if len(a_fmts) > 1 else ("m4a" if audio_only else base_merge_fmt)
        out_file = dest_path.with_suffix(f".{tracks[0].get('ext', 'mp4')}") if (len(tracks) == 1 and audio_only) else dest_path.with_suffix(f".{merge_fmt}")
        if len(tracks) == 1 and str(tracks[0].get("ext", "")).lower() == out_file.suffix.lstrip(".").lower():
            part_paths[0].replace(out_file)
            return out_file

        if on_progress:
            on_progress({"status": "merging"})
        cmd = [FFMPEG_BIN, "-y"]
        for p in part_paths:
            cmd += ["-i", str(p)]
        for i in range(len(part_paths)):
            cmd += ["-map", str(i)]
        cmd += ["-c", "copy"]
        if out_file.suffix.lower() == ".mp4":
            cmd += ["-movflags", "+faststart"]
        cmd.append(str(out_file))

        proc = await asyncio.to_thread(
            subprocess.run,
            cmd,
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not out_file.exists():
            raise RuntimeError(f"FFmpeg turbo mux failed: {proc.stderr[-300:]}")
        return out_file
    finally:
        for p in part_paths:
            p.unlink(missing_ok=True)


async def sniff_embed_media_url(
    url: str,
    headers: dict[str, str] | None = None,
    proxy: str | None = None,
) -> tuple[str, str] | None:
    """Resolve obfuscated VOE / Filemoon / generic iframe embed HTML into direct HLS/DASH/MP4 URL."""
    async with create_session() as sess:
        cur_url = url
        html = ""
        for _ in range(2):
            resp = await sess.get(cur_url, headers=headers or {}, proxy=proxy, allow_redirects=True, timeout=12)
            cur_url = str(resp.url)
            if resp.status_code >= 400:
                return None
            html = resp.text
            m_js = re.search(
                r"""(?:window\.location(?:\.href)?\s*=|location\.replace\()\s*['"](https?://[^'"]+)['"]""",
                html,
            )
            if m_js:
                cur_url = m_js.group(1)
                continue
            m_meta = re.search(r'<meta[^>]+http-equiv=["\']refresh["\'][^>]+content=["\'][^"\']*url=([^"\'>\s]+)', html, re.I)
            if m_meta:
                cur_url = urljoin(cur_url, m_meta.group(1))
                continue
            break

    clean = html.replace("\\/", "/")
    # 1) Plaintext HLS (.m3u8)
    m_hls = re.search(r"""https?://[^\s"'<>\\]+\.m3u8(?:\?[^\s"'<>\\]*)?""", clean, re.I)
    if m_hls:
        return m_hls.group(0), "hls"

    # 2) Base64-encoded HTTP/HTTPS URLs (e.g. aHR0cHM6... / aHR0cDov... common on VOE & embed hosts)
    for b64 in re.findall(r"aHR0c(?:Dov|HM6)[A-Za-z0-9+/=_-]{10,}", clean):
        pad = b64 + ("=" * ((4 - len(b64) % 4) % 4))
        try:
            decoded = base64.b64decode(pad.replace("-", "+").replace("_", "/")).decode("utf-8", errors="ignore")
        except Exception:
            continue
        m_inner = re.search(r"https?://[^\s\"'<>]+", decoded)
        if m_inner:
            cand = m_inner.group(0)
            low = cand.lower()
            if ".m3u8" in low:
                return cand, "hls"
            if ".mpd" in low:
                return cand, "dash"
            if ".mp4" in low or ".webm" in low:
                return cand, "direct"

    # 3) DASH (.mpd)
    m_mpd = re.search(r"""https?://[^\s"'<>\\]+\.mpd(?:\?[^\s"'<>\\]*)?""", clean, re.I)
    if m_mpd:
        return m_mpd.group(0), "dash"

    # 4) <meta property="og:video"> / <source src> / direct .mp4
    m_meta_vid = re.search(
        r"""<meta[^>]+property=["']og:video(?::url|:secure_url)?["'][^>]+content=["']([^"']+)["']""",
        clean,
        re.I,
    )
    if m_meta_vid:
        u = urljoin(cur_url, m_meta_vid.group(1))
        return u, ("hls" if ".m3u8" in u.lower() else "direct")

    m_src = re.search(r"""<source[^>]+src=["']([^"']+)["']""", clean, re.I)
    if m_src and not m_src.group(1).startswith("blob:"):
        u = urljoin(cur_url, m_src.group(1))
        return u, ("hls" if ".m3u8" in u.lower() else ("dash" if ".mpd" in u.lower() else "direct"))

    m_mp4 = re.search(r"""https?://[^\s"'<>\\]+\.mp4(?:\?[^\s"'<>\\]*)?""", clean, re.I)
    if m_mp4:
        return m_mp4.group(0), "direct"
    return None


async def download_multitrack_media(
    url: str,
    dest_path: Path,
    video_format_id: str | None = None,
    audio_format_ids: list[str] | None = None,
    subtitle_langs: list[str] | None = None,
    headers: dict[str, str] | None = None,
    proxy: str | None = None,
    connections: int = 12,
    audio_only: bool = False,
    cancel_event: threading.Event | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> Path:
    try:
        turbo_path = await _turbo_download_direct_tracks(
            url,
            dest_path,
            video_format_id=video_format_id,
            audio_format_ids=audio_format_ids,
            subtitle_langs=subtitle_langs,
            headers=headers,
            proxy=proxy,
            connections=connections,
            audio_only=audio_only,
            cancel_event=cancel_event,
            on_progress=on_progress,
        )
        if turbo_path and turbo_path.exists():
            return turbo_path
    except DownloadCancelledError:
        raise
    except Exception:
        pass

    return await asyncio.to_thread(
        _download_multitrack_sync,
        url,
        dest_path,
        video_format_id,
        audio_format_ids,
        subtitle_langs,
        headers,
        proxy,
        connections,
        audio_only,
        cancel_event,
        on_progress,
    )
