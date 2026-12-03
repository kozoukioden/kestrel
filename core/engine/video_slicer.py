"""Zero-Download Video Slicer: cut exact time ranges from remote HLS/DASH or progressive HTTP video without full download."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any

from core.config import FFMPEG_BIN, FFPROBE_BIN
from core.database import Database
from core.engine.hls_dash import (
    MediaSegmentItem,
    download_hls_segments_to_mp4,
    parse_mpd,
    resolve_hls_master_tracks,
    resolve_hls_media_playlist,
)
from core.engine.tunnel import AdaptiveTunnelResolver
from core.models import TunnelTier


async def inspect_sliceable_source(
    url: str,
    tunnel: AdaptiveTunnelResolver,
    headers: dict[str, str] | None = None,
    preferred_tier: TunnelTier | None = None,
) -> dict[str, Any]:
    low = url.lower()
    if ".m3u8" in low:
        media_url, pl, tier = await resolve_hls_media_playlist(url, tunnel, headers=headers, preferred_tier=preferred_tier)
        return {
            "kind": "hls",
            "url": media_url,
            "duration_sec": round(pl.total_duration, 2),
            "segment_count": len(pl.segments),
            "tier": tier.value,
        }
    if ".mpd" in low:
        probe = await tunnel.probe(url, headers=headers, preferred_tier=preferred_tier)
        _, _, raw = await tunnel.fetch_full_bytes(probe.final_url, headers=headers, tier=probe.tunnel_tier)
        segs = parse_mpd(raw.decode("utf-8", errors="replace"), probe.final_url)
        dur = sum(s.duration for s in segs)
        return {
            "kind": "dash",
            "url": probe.final_url,
            "duration_sec": round(dur, 2),
            "segment_count": len(segs),
            "tier": probe.tunnel_tier.value,
        }

    # Progressive HTTP video via ffprobe if available
    duration = 0.0
    if FFPROBE_BIN:
        proc = await asyncio.to_thread(
            subprocess.run,
            [
                FFPROBE_BIN,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                url,
            ],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            try:
                duration = float(proc.stdout.strip())
            except ValueError:
                duration = 0.0
    probe = await tunnel.probe(url, headers=headers, preferred_tier=preferred_tier)
    return {
        "kind": "progressive",
        "url": probe.final_url,
        "duration_sec": round(duration, 2),
        "total_bytes": probe.total_bytes,
        "tier": probe.tunnel_tier.value,
    }


async def slice_remote_video(
    url: str,
    start_sec: float,
    end_sec: float,
    dest_path: Path,
    tunnel: AdaptiveTunnelResolver,
    db: Database,
    headers: dict[str, str] | None = None,
    accurate_reencode: bool = False,
    preferred_tier: TunnelTier | None = None,
) -> dict[str, Any]:
    if end_sec <= start_sec:
        raise ValueError("end_sec must be greater than start_sec")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    low = url.lower()

    # Check HLS or DASH manifest first
    segments: list[MediaSegmentItem] = []
    audio_segments: list[MediaSegmentItem] | None = None
    tier = TunnelTier.DIRECT
    total_dur = 0.0

    if ".m3u8" in low or ".mpd" in low:
        if ".m3u8" in low:
            _, pl, audio_pl, tier = await resolve_hls_master_tracks(url, tunnel, headers=headers, preferred_tier=preferred_tier)
            segments = pl.segments
            if audio_pl and audio_pl.segments:
                audio_segments = [
                    s for s in audio_pl.segments if (s.start_time + s.duration) > start_sec and s.start_time < end_sec
                ]
            total_dur = pl.total_duration
        else:
            probe = await tunnel.probe(url, headers=headers, preferred_tier=preferred_tier)
            tier = probe.tunnel_tier
            _, _, raw = await tunnel.fetch_full_bytes(probe.final_url, headers=headers, tier=tier)
            segments = parse_mpd(raw.decode("utf-8", errors="replace"), probe.final_url)
            total_dur = sum(s.duration for s in segments)

    if segments:
        selected = [
            s for s in segments
            if (s.start_time + s.duration) > start_sec and s.start_time < end_sec
        ]
        if not selected:
            raise RuntimeError(f"No segments overlap interval [{start_sec}, {end_sec}]")

        tmp_raw_mp4 = dest_path.with_suffix(".slice_tmp.mp4")
        fetched_bytes = await download_hls_segments_to_mp4(
            selected,
            tmp_raw_mp4,
            tunnel,
            tier,
            headers=headers,
            audio_segments=audio_segments or None,
        )

        rel_start = max(0.0, start_sec - selected[0].start_time)
        clip_dur = end_sec - start_sec

        if FFMPEG_BIN:
            cmd = [
                FFMPEG_BIN,
                "-y",
                "-ss",
                f"{rel_start:.3f}",
                "-i",
                str(tmp_raw_mp4),
                "-t",
                f"{clip_dur:.3f}",
            ]
            if accurate_reencode:
                cmd += ["-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac"]
            else:
                cmd += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
            cmd += ["-movflags", "+faststart", str(dest_path)]
            proc = await asyncio.to_thread(
                subprocess.run,
                cmd,
                capture_output=True,
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and dest_path.exists():
                tmp_raw_mp4.unlink(missing_ok=True)
            else:
                tmp_raw_mp4.replace(dest_path)
        else:
            tmp_raw_mp4.replace(dest_path)

        # Estimate full stream size from selected segment average bytes
        avg_seg_bytes = fetched_bytes / max(1, len(selected))
        estimated_full_bytes = int(avg_seg_bytes * len(segments))
        saved_bytes = max(0, estimated_full_bytes - fetched_bytes)
        db.record_saving(
            "video_slicer",
            f"Sliced {clip_dur:.1f}s ({len(selected)}/{len(segments)} segments) from {dest_path.name}",
            estimated_full_bytes,
            fetched_bytes,
        )
        return {
            "file_path": str(dest_path),
            "segments_total": len(segments),
            "segments_fetched": len(selected),
            "bytes_fetched": fetched_bytes,
            "estimated_full_bytes": estimated_full_bytes,
            "bytes_saved": saved_bytes,
            "total_duration": round(total_dur, 2),
        }

    # Progressive HTTP MP4 / remote URL range-seek via FFmpeg
    probe = await tunnel.probe(url, headers=headers, preferred_tier=preferred_tier)
    if not FFMPEG_BIN:
        raise RuntimeError("FFmpeg is required for progressive remote video slicing")
    header_arg = "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items())
    cmd = [FFMPEG_BIN, "-y"]
    if header_arg:
        cmd += ["-headers", header_arg]
    cmd += ["-ss", f"{start_sec:.3f}", "-to", f"{end_sec:.3f}", "-i", probe.final_url]
    if accurate_reencode:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac"]
    else:
        cmd += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
    cmd += ["-movflags", "+faststart", str(dest_path)]
    proc = await asyncio.to_thread(
        subprocess.run,
        cmd,
        capture_output=True,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg slice failed: {proc.stderr[-300:]}")
    out_size = dest_path.stat().st_size if dest_path.exists() else 0
    full_est = max(out_size, probe.total_bytes)
    saved = max(0, full_est - out_size)
    db.record_saving("video_slicer", f"Sliced {end_sec - start_sec:.1f}s clip -> {dest_path.name}", full_est, out_size)
    return {
        "file_path": str(dest_path),
        "segments_total": 1,
        "segments_fetched": 1,
        "bytes_fetched": out_size,
        "estimated_full_bytes": full_est,
        "bytes_saved": saved,
        "total_duration": None,
    }
