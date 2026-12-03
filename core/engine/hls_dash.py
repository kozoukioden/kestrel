"""HLS (.m3u8) & DASH (.mpd) parser, AES-128 decryptor, parallel downloader, and Live DVR recorder."""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable
from urllib.parse import urljoin

from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from core.config import FFMPEG_BIN
from core.engine.tunnel import AdaptiveTunnelResolver, create_session
from core.models import TunnelTier


@dataclass
class MediaSegmentItem:
    index: int
    url: str
    duration: float
    start_time: float
    key_uri: str | None = None
    key_iv: bytes | None = None
    init_url: str | None = None
    byte_range: tuple[int, int] | None = None


@dataclass
class HlsVariant:
    url: str
    bandwidth: int
    resolution: str
    codecs: str = ""
    audio_group: str | None = None


@dataclass
class ParsedPlaylist:
    is_master: bool
    is_live: bool = False
    variants: list[HlsVariant] = field(default_factory=list)
    segments: list[MediaSegmentItem] = field(default_factory=list)
    total_duration: float = 0.0
    media_sequence: int = 0
    audio_tracks: list[dict[str, str]] = field(default_factory=list)


def _parse_attrs(attr_str: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in re.finditer(r'([A-Z0-9-]+)=("([^"]*)"|([^,]*))', attr_str):
        key = m.group(1)
        val = m.group(3) if m.group(3) is not None else (m.group(4) or "")
        out[key] = val
    return out


def parse_m3u8(content: str, base_url: str) -> ParsedPlaylist:
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    if any(ln.startswith("#EXT-X-STREAM-INF:") for ln in lines):
        variants: list[HlsVariant] = []
        audio_tracks: list[dict[str, str]] = []
        i = 0
        while i < len(lines):
            ln = lines[i]
            if ln.startswith("#EXT-X-MEDIA:"):
                attrs = _parse_attrs(ln.split(":", 1)[1])
                if attrs.get("TYPE") == "AUDIO" and attrs.get("URI"):
                    audio_tracks.append(
                        {
                            "group_id": attrs.get("GROUP-ID", ""),
                            "name": attrs.get("NAME", ""),
                            "lang": attrs.get("LANGUAGE", ""),
                            "url": urljoin(base_url, attrs["URI"]),
                        }
                    )
            elif ln.startswith("#EXT-X-STREAM-INF:"):
                attrs = _parse_attrs(ln.split(":", 1)[1])
                if i + 1 < len(lines) and not lines[i + 1].startswith("#"):
                    variants.append(
                        HlsVariant(
                            url=urljoin(base_url, lines[i + 1]),
                            bandwidth=int(attrs.get("BANDWIDTH", "0") or "0"),
                            resolution=attrs.get("RESOLUTION", ""),
                            codecs=attrs.get("CODECS", ""),
                            audio_group=attrs.get("AUDIO"),
                        )
                    )
                    i += 1
            i += 1
        variants.sort(key=lambda v: v.bandwidth, reverse=True)
        return ParsedPlaylist(is_master=True, variants=variants, audio_tracks=audio_tracks)

    is_live = "#EXT-X-ENDLIST" not in content
    media_seq = 0
    current_key_uri: str | None = None
    current_key_iv: bytes | None = None
    current_init_url: str | None = None
    pending_dur = 2.0
    pending_range: tuple[int, int] | None = None
    last_byterange_end = 0
    cum_time = 0.0
    segments: list[MediaSegmentItem] = []

    for ln in lines:
        if ln.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            media_seq = int(ln.split(":", 1)[1].strip() or "0")
        elif ln.startswith("#EXT-X-KEY:"):
            attrs = _parse_attrs(ln.split(":", 1)[1])
            method = attrs.get("METHOD", "NONE")
            if method == "AES-128" and attrs.get("URI"):
                current_key_uri = urljoin(base_url, attrs["URI"])
                iv_hex = attrs.get("IV", "")
                if iv_hex.lower().startswith("0x"):
                    current_key_iv = bytes.fromhex(iv_hex[2:].zfill(32))
                else:
                    current_key_iv = None
            else:
                current_key_uri = None
                current_key_iv = None
        elif ln.startswith("#EXT-X-MAP:"):
            attrs = _parse_attrs(ln.split(":", 1)[1])
            if attrs.get("URI"):
                current_init_url = urljoin(base_url, attrs["URI"])
        elif ln.startswith("#EXTINF:"):
            val = ln.split(":", 1)[1].split(",", 1)[0].strip()
            try:
                pending_dur = float(val)
            except ValueError:
                pending_dur = 2.0
        elif ln.startswith("#EXT-X-BYTERANGE:"):
            spec = ln.split(":", 1)[1].strip()
            if "@" in spec:
                length_s, off_s = spec.split("@", 1)
                start_b = int(off_s)
            else:
                length_s = spec
                start_b = last_byterange_end
            end_b = start_b + int(length_s) - 1
            pending_range = (start_b, end_b)
            last_byterange_end = end_b + 1
        elif not ln.startswith("#"):
            seq_idx = media_seq + len(segments)
            iv = current_key_iv if current_key_iv is not None else seq_idx.to_bytes(16, "big")
            segments.append(
                MediaSegmentItem(
                    index=seq_idx,
                    url=urljoin(base_url, ln),
                    duration=pending_dur,
                    start_time=cum_time,
                    key_uri=current_key_uri,
                    key_iv=iv if current_key_uri else None,
                    init_url=current_init_url,
                    byte_range=pending_range,
                )
            )
            cum_time += pending_dur
            pending_range = None

    return ParsedPlaylist(
        is_master=False,
        is_live=is_live,
        segments=segments,
        total_duration=cum_time,
        media_sequence=media_seq,
    )


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _parse_iso_duration(val: str) -> float:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?", val or "")
    if not m:
        return 0.0
    h = float(m.group(1) or 0)
    mi = float(m.group(2) or 0)
    s = float(m.group(3) or 0)
    return h * 3600 + mi * 60 + s


def parse_mpd(content: str, base_url: str) -> list[MediaSegmentItem]:
    """Parse DASH MPD XML SegmentList / SegmentTemplate + SegmentTimeline."""
    root = ET.fromstring(content)
    total_dur = _parse_iso_duration(root.attrib.get("mediaPresentationDuration", ""))
    best_segments: list[MediaSegmentItem] = []
    best_bw = -1

    for elem in root.iter():
        if _strip_ns(elem.tag) != "AdaptationSet":
            continue
        mime = elem.attrib.get("mimeType", "")
        if "audio" in mime and best_segments:
            continue
        for rep in elem:
            if _strip_ns(rep.tag) != "Representation":
                continue
            bw = int(rep.attrib.get("bandwidth", "0") or "0")
            if bw < best_bw and best_segments:
                continue
            segs: list[MediaSegmentItem] = []
            # Find SegmentTemplate or SegmentList
            st = None
            sl = None
            for child in list(rep) + list(elem):
                t = _strip_ns(child.tag)
                if t == "SegmentTemplate" and st is None:
                    st = child
                elif t == "SegmentList" and sl is None:
                    sl = child

            if st is not None:
                timescale = float(st.attrib.get("timescale", "1") or "1")
                media_tpl = st.attrib.get("media", "")
                init_tpl = st.attrib.get("initialization", "")
                rep_id = rep.attrib.get("id", "")
                init_url = urljoin(base_url, init_tpl.replace("$RepresentationID$", rep_id)) if init_tpl else None
                start_num = int(st.attrib.get("startNumber", "1") or "1")
                timeline = next((c for c in st if _strip_ns(c.tag) == "SegmentTimeline"), None)
                if timeline is not None:
                    cur_t = 0
                    seg_num = start_num
                    cum_sec = 0.0
                    for s_node in timeline:
                        if _strip_ns(s_node.tag) != "S":
                            continue
                        if "t" in s_node.attrib:
                            cur_t = int(s_node.attrib["t"])
                        d_ticks = int(s_node.attrib["d"])
                        r_count = int(s_node.attrib.get("r", "0") or "0")
                        for _ in range(r_count + 1):
                            u = media_tpl.replace("$RepresentationID$", rep_id).replace("$Number$", str(seg_num)).replace("$Time$", str(cur_t))
                            dur_s = d_ticks / timescale
                            segs.append(
                                MediaSegmentItem(
                                    index=seg_num,
                                    url=urljoin(base_url, u),
                                    duration=dur_s,
                                    start_time=cum_sec,
                                    init_url=init_url,
                                )
                            )
                            cum_sec += dur_s
                            cur_t += d_ticks
                            seg_num += 1
                elif "duration" in st.attrib and total_dur > 0:
                    seg_dur = float(st.attrib["duration"]) / timescale
                    count = max(1, int((total_dur / seg_dur) + 0.999))
                    for n in range(count):
                        num = start_num + n
                        u = media_tpl.replace("$RepresentationID$", rep_id).replace("$Number$", str(num))
                        segs.append(
                            MediaSegmentItem(
                                index=num,
                                url=urljoin(base_url, u),
                                duration=seg_dur,
                                start_time=n * seg_dur,
                                init_url=init_url,
                            )
                        )
            elif sl is not None:
                seg_dur = float(sl.attrib.get("duration", "2")) / float(sl.attrib.get("timescale", "1"))
                cum = 0.0
                for idx, su in enumerate(c for c in sl if _strip_ns(c.tag) == "SegmentURL"):
                    m_url = su.attrib.get("media", "")
                    if m_url:
                        segs.append(
                            MediaSegmentItem(
                                index=idx,
                                url=urljoin(base_url, m_url),
                                duration=seg_dur,
                                start_time=cum,
                            )
                        )
                        cum += seg_dur

            if segs:
                best_bw = bw
                best_segments = segs

    return best_segments


def decrypt_aes128(data: bytes, key: bytes, iv: bytes) -> bytes:
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    dec = cipher.decryptor()
    padded = dec.update(data) + dec.finalize()
    unpadder = sym_padding.PKCS7(128).unpadder()
    try:
        return unpadder.update(padded) + unpadder.finalize()
    except ValueError:
        return padded


async def resolve_hls_master_tracks(
    url: str,
    tunnel: AdaptiveTunnelResolver,
    headers: dict[str, str] | None = None,
    preferred_tier: TunnelTier | None = None,
) -> tuple[str, ParsedPlaylist, ParsedPlaylist | None, TunnelTier]:
    probe = await tunnel.probe(url, headers=headers, preferred_tier=preferred_tier)
    tier = probe.tunnel_tier
    _, _, raw = await tunnel.fetch_full_bytes(probe.final_url, headers=headers, tier=tier)
    pl = parse_m3u8(raw.decode("utf-8", errors="replace"), probe.final_url)
    if pl.is_master and pl.variants:
        best = pl.variants[0]
        _, _, raw2 = await tunnel.fetch_full_bytes(best.url, headers=headers, tier=tier)
        pl2 = parse_m3u8(raw2.decode("utf-8", errors="replace"), best.url)
        audio_pl: ParsedPlaylist | None = None
        if pl.audio_tracks:
            chosen_audio = next((a for a in pl.audio_tracks if best.audio_group and a.get("group_id") == best.audio_group), pl.audio_tracks[0])
            try:
                _, _, a_raw = await tunnel.fetch_full_bytes(chosen_audio["url"], headers=headers, tier=tier)
                audio_pl = parse_m3u8(a_raw.decode("utf-8", errors="replace"), chosen_audio["url"])
            except Exception:
                audio_pl = None
        return best.url, pl2, audio_pl, tier
    return probe.final_url, pl, None, tier


async def resolve_hls_media_playlist(
    url: str,
    tunnel: AdaptiveTunnelResolver,
    headers: dict[str, str] | None = None,
    preferred_tier: TunnelTier | None = None,
) -> tuple[str, ParsedPlaylist, TunnelTier]:
    media_url, pl, _, tier = await resolve_hls_master_tracks(url, tunnel, headers=headers, preferred_tier=preferred_tier)
    return media_url, pl, tier


def _strip_fake_image_prefix(data: bytes) -> bytes:
    """Strip spoofed PNG/GIF image wrappers hiding raw MPEG-TS (0x47) segments."""
    if not data.startswith((b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a")):
        return data
    limit = min(512, len(data))
    for i in range(limit):
        if data[i] == 0x47 and (i + 188 >= len(data) or data[i + 188] == 0x47):
            return data[i:]
    return data


async def _fetch_track_segments(
    segments: list[MediaSegmentItem],
    out_raw: Path,
    tmp_dir: Path,
    prefix: str,
    tunnel: AdaptiveTunnelResolver,
    tier: TunnelTier,
    headers: dict[str, str] | None,
    concurrency: int,
    key_cache: dict[str, bytes],
    init_cache: dict[str, bytes],
    lock: asyncio.Lock,
    on_seg_done: Callable[[int], Awaitable[None]] | None = None,
) -> int:
    sem = asyncio.Semaphore(concurrency)
    ordered_files: list[Path | None] = [None] * len(segments)
    total_bytes = 0
    proxy_url = await tunnel.resolve_proxy_url(segments[0].url) if (segments and tier == TunnelTier.PROXY_PASSTHROUGH) else None
    shared_session = create_session() if tier != TunnelTier.BROWSER_VPN_RELAY else None

    async def _fetch_url_pooled(u: str, byte_range: tuple[int, int] | None = None) -> bytes:
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                if shared_session is None:
                    if byte_range:
                        return await tunnel.fetch_range_bytes(u, byte_range[0], byte_range[1], headers=headers, tier=tier)
                    _, _, body = await tunnel.fetch_full_bytes(u, headers=headers, tier=tier)
                    return body
                req_h = dict(headers or {})
                if byte_range:
                    req_h["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
                resp = await shared_session.get(u, headers=req_h, proxy=proxy_url, allow_redirects=True, timeout=30)
                if resp.status_code >= 400:
                    raise RuntimeError(f"HTTP {resp.status_code} fetching segment {u}")
                return resp.content
            except Exception as exc:
                last_err = exc
                if attempt < 2:
                    await asyncio.sleep(0.3 * (attempt + 1))
        assert last_err is not None
        raise last_err

    async def _fetch_one(pos: int, seg: MediaSegmentItem) -> None:
        nonlocal total_bytes
        async with sem:
            raw = await _fetch_url_pooled(seg.url, seg.byte_range)

            if seg.key_uri:
                key = key_cache.get(seg.key_uri)
                if key is None:
                    kbytes = await _fetch_url_pooled(seg.key_uri)
                    key = kbytes[:16]
                    async with lock:
                        key_cache.setdefault(seg.key_uri, key)
                iv = seg.key_iv or seg.index.to_bytes(16, "big")
                raw = decrypt_aes128(raw, key, iv)

            raw = _strip_fake_image_prefix(raw)

            if seg.init_url:
                init_bytes = init_cache.get(seg.init_url)
                if init_bytes is None:
                    init_bytes = await _fetch_url_pooled(seg.init_url)
                    async with lock:
                        init_cache.setdefault(seg.init_url, init_bytes)
                if pos == 0:
                    raw = init_bytes + raw

            seg_path = tmp_dir / f"{prefix}_{pos:06d}.ts"
            seg_path.write_bytes(raw)
            ordered_files[pos] = seg_path
            async with lock:
                total_bytes += len(raw)
            if on_seg_done:
                await on_seg_done(len(raw))

    try:
        await asyncio.gather(*(_fetch_one(i, s) for i, s in enumerate(segments)))
    finally:
        if shared_session is not None:
            await shared_session.close()
    with open(out_raw, "wb") as out_f:
        for p in ordered_files:
            if p and p.exists():
                out_f.write(p.read_bytes())
    return total_bytes


async def download_hls_segments_to_mp4(
    segments: list[MediaSegmentItem],
    dest_mp4: Path,
    tunnel: AdaptiveTunnelResolver,
    tier: TunnelTier,
    headers: dict[str, str] | None = None,
    concurrency: int = 12,
    on_progress: Callable[[int, int, int], Awaitable[None]] | None = None,
    audio_segments: list[MediaSegmentItem] | None = None,
) -> int:
    """Download HLS segments in parallel (including split audio track, AES-128 & fMP4 init) and remux with FFmpeg."""
    if not segments:
        raise RuntimeError("No media segments to download")
    dest_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="kestrel_hls_"))
    key_cache: dict[str, bytes] = {}
    init_cache: dict[str, bytes] = {}
    total_fetched = 0
    completed = 0
    total_count = len(segments) + (len(audio_segments) if audio_segments else 0)
    lock = asyncio.Lock()

    async def _tick(n_bytes: int) -> None:
        nonlocal total_fetched, completed
        async with lock:
            total_fetched += n_bytes
            completed += 1
            c_snap, tf_snap = completed, total_fetched
        if on_progress:
            await on_progress(c_snap, total_count, tf_snap)

    try:
        concat_video = tmp_dir / "joined_video.ts"
        tasks = [
            _fetch_track_segments(segments, concat_video, tmp_dir, "v", tunnel, tier, headers, concurrency, key_cache, init_cache, lock, _tick)
        ]
        concat_audio = tmp_dir / "joined_audio.ts"
        if audio_segments:
            tasks.append(
                _fetch_track_segments(audio_segments, concat_audio, tmp_dir, "a", tunnel, tier, headers, concurrency, key_cache, init_cache, lock, _tick)
            )
        await asyncio.gather(*tasks)

        if FFMPEG_BIN:
            if audio_segments and concat_audio.exists():
                cmd = [
                    FFMPEG_BIN,
                    "-y",
                    "-i",
                    str(concat_video),
                    "-i",
                    str(concat_audio),
                    "-c",
                    "copy",
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-shortest",
                    "-movflags",
                    "+faststart",
                    str(dest_mp4),
                ]
            else:
                cmd = [
                    FFMPEG_BIN,
                    "-y",
                    "-i",
                    str(concat_video),
                    "-c",
                    "copy",
                    "-movflags",
                    "+faststart",
                    str(dest_mp4),
                ]
            proc = await asyncio.to_thread(
                subprocess.run,
                cmd,
                capture_output=True,
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0:
                shutil.copy2(concat_video, dest_mp4)
        else:
            shutil.copy2(concat_video, dest_mp4)

        return total_fetched
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


class LiveDvrRecorder:
    """Sliding-window Live HLS DVR recorder that streams segments continuously until stopped."""

    def __init__(
        self,
        m3u8_url: str,
        dest_mp4: Path,
        tunnel: AdaptiveTunnelResolver,
        headers: dict[str, str] | None = None,
        preferred_tier: TunnelTier | None = None,
    ) -> None:
        self.m3u8_url = m3u8_url
        self.dest_mp4 = dest_mp4
        self.tunnel = tunnel
        self.headers = headers or {}
        self.preferred_tier = preferred_tier
        self._stop = False
        self.bytes_recorded = 0
        self.duration_recorded = 0.0

    def stop(self) -> None:
        self._stop = True

    async def run(self, on_tick: Callable[[int, float], Awaitable[None]] | None = None) -> Path:
        self.dest_mp4.parent.mkdir(parents=True, exist_ok=True)
        tmp_ts = self.dest_mp4.with_suffix(".live.ts")
        media_url, pl, tier = await resolve_hls_media_playlist(
            self.m3u8_url, self.tunnel, headers=self.headers, preferred_tier=self.preferred_tier
        )
        seen_indices: set[int] = set()
        key_cache: dict[str, bytes] = {}
        init_sent = False

        with open(tmp_ts, "wb") as out_f:
            while not self._stop:
                for seg in pl.segments:
                    if self._stop:
                        break
                    if seg.index in seen_indices:
                        continue
                    seen_indices.add(seg.index)
                    try:
                        if seg.byte_range:
                            raw = await self.tunnel.fetch_range_bytes(
                                seg.url, seg.byte_range[0], seg.byte_range[1], headers=self.headers, tier=tier
                            )
                        else:
                            _, _, raw = await self.tunnel.fetch_full_bytes(seg.url, headers=self.headers, tier=tier)
                        if seg.key_uri:
                            if seg.key_uri not in key_cache:
                                _, _, kbytes = await self.tunnel.fetch_full_bytes(seg.key_uri, headers=self.headers, tier=tier)
                                key_cache[seg.key_uri] = kbytes[:16]
                            raw = decrypt_aes128(raw, key_cache[seg.key_uri], seg.key_iv or seg.index.to_bytes(16, "big"))
                        if seg.init_url and not init_sent:
                            _, _, ibytes = await self.tunnel.fetch_full_bytes(seg.init_url, headers=self.headers, tier=tier)
                            raw = ibytes + raw
                            init_sent = True
                    except Exception:
                        continue
                    out_f.write(raw)
                    out_f.flush()
                    self.bytes_recorded += len(raw)
                    self.duration_recorded += seg.duration
                    if on_tick:
                        await on_tick(self.bytes_recorded, self.duration_recorded)

                if not pl.is_live or self._stop:
                    break
                await asyncio.sleep(2.0)
                try:
                    _, _, next_raw = await self.tunnel.fetch_full_bytes(media_url, headers=self.headers, tier=tier)
                    pl = parse_m3u8(next_raw.decode("utf-8", errors="replace"), media_url)
                except Exception:
                    continue

        if FFMPEG_BIN and tmp_ts.exists() and tmp_ts.stat().st_size > 0:
            proc = await asyncio.to_thread(
                subprocess.run,
                [FFMPEG_BIN, "-y", "-i", str(tmp_ts), "-c", "copy", "-movflags", "+faststart", str(self.dest_mp4)],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0:
                tmp_ts.unlink(missing_ok=True)
                return self.dest_mp4
        if tmp_ts.exists():
            tmp_ts.replace(self.dest_mp4)
        return self.dest_mp4
