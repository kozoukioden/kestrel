"""Pure-Python Asyncio BitTorrent & Magnet Engine (BEP-3, BEP-9/10 ut_metadata, BEP-15 UDP, Selective & Sequential)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import random
import re
import socket
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlparse

from curl_cffi.requests import AsyncSession


# --- Bencode codec ---

def bencode(obj: Any) -> bytes:
    if isinstance(obj, int):
        return f"i{obj}e".encode("ascii")
    if isinstance(obj, bytes):
        return f"{len(obj)}:".encode("ascii") + obj
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        return f"{len(raw)}:".encode("ascii") + raw
    if isinstance(obj, (list, tuple)):
        return b"l" + b"".join(bencode(x) for x in obj) + b"e"
    if isinstance(obj, dict):
        items = []
        for k, v in sorted(obj.items(), key=lambda kv: kv[0].encode("utf-8") if isinstance(kv[0], str) else kv[0]):
            kb = k.encode("utf-8") if isinstance(k, str) else k
            items.append(bencode(kb) + bencode(v))
        return b"d" + b"".join(items) + b"e"
    raise TypeError(f"Unsupported bencode type: {type(obj)}")


def _bdecode_at(data: bytes, idx: int) -> tuple[Any, int]:
    ch = data[idx : idx + 1]
    if ch == b"i":
        end = data.index(b"e", idx + 1)
        return int(data[idx + 1 : end]), end + 1
    if ch == b"l":
        idx += 1
        out = []
        while data[idx : idx + 1] != b"e":
            val, idx = _bdecode_at(data, idx)
            out.append(val)
        return out, idx + 1
    if ch == b"d":
        idx += 1
        out_d: dict[bytes, Any] = {}
        while data[idx : idx + 1] != b"e":
            k, idx = _bdecode_at(data, idx)
            v, idx = _bdecode_at(data, idx)
            out_d[k] = v
        return out_d, idx + 1
    if ch.isdigit():
        colon = data.index(b":", idx)
        length = int(data[idx:colon])
        start = colon + 1
        return data[start : start + length], start + length
    raise ValueError(f"Invalid bencode token at {idx}: {ch!r}")


def bdecode(data: bytes) -> Any:
    val, _ = _bdecode_at(data, 0)
    return val


@dataclass
class TorrentFileItem:
    index: int
    path: str
    length: int
    offset: int
    selected: bool = True


@dataclass
class ParsedTorrent:
    info_hash: bytes
    info_hash_hex: str
    name: str
    piece_length: int
    pieces: list[bytes]
    total_length: int
    trackers: list[str]
    files: list[TorrentFileItem]
    raw_info: dict[bytes, Any] = field(default_factory=dict)


def parse_magnet_uri(uri: str) -> dict[str, Any]:
    parsed = urlparse(uri)
    if parsed.scheme.lower() != "magnet":
        raise ValueError("Not a magnet URI")
    qs = parse_qs(parsed.query)
    info_hash: bytes | None = None
    for xt in qs.get("xt", []):
        if xt.lower().startswith("urn:btih:"):
            raw_hash = xt.split(":", 2)[2].strip()
            if len(raw_hash) == 40:
                info_hash = bytes.fromhex(raw_hash)
            elif len(raw_hash) == 32:
                info_hash = base64.b32decode(raw_hash.upper())
            break
    if not info_hash or len(info_hash) != 20:
        raise ValueError("Magnet URI missing valid BTIH info hash")
    name = unquote((qs.get("dn") or [info_hash.hex()])[0])
    trackers = [unquote(t) for t in qs.get("tr", [])]
    return {
        "info_hash": info_hash,
        "info_hash_hex": info_hash.hex(),
        "name": name,
        "trackers": trackers,
    }


def parse_torrent_bytes(raw: bytes) -> ParsedTorrent:
    meta = bdecode(raw)
    if not isinstance(meta, dict) or b"info" not in meta:
        raise ValueError("Invalid .torrent file")
    info = meta[b"info"]
    info_bytes = bencode(info)
    info_hash = hashlib.sha1(info_bytes).digest()
    name = info.get(b"name", b"torrent").decode("utf-8", errors="replace")
    piece_length = int(info[b"piece length"])
    pieces_blob = info[b"pieces"]
    pieces = [pieces_blob[i : i + 20] for i in range(0, len(pieces_blob), 20)]

    files: list[TorrentFileItem] = []
    offset = 0
    if b"files" in info:
        for idx, f in enumerate(info[b"files"]):
            flen = int(f[b"length"])
            parts = [p.decode("utf-8", errors="replace") for p in f[b"path"]]
            files.append(TorrentFileItem(index=idx, path="/".join(parts), length=flen, offset=offset))
            offset += flen
    else:
        flen = int(info[b"length"])
        files.append(TorrentFileItem(index=0, path=name, length=flen, offset=0))
        offset = flen

    trackers: list[str] = []
    if b"announce" in meta:
        trackers.append(meta[b"announce"].decode("utf-8", errors="replace"))
    for tier in meta.get(b"announce-list", []):
        for tr in tier:
            u = tr.decode("utf-8", errors="replace")
            if u not in trackers:
                trackers.append(u)

    return ParsedTorrent(
        info_hash=info_hash,
        info_hash_hex=info_hash.hex(),
        name=name,
        piece_length=piece_length,
        pieces=pieces,
        total_length=offset,
        trackers=trackers,
        files=files,
        raw_info=info,
    )


def compute_selected_pieces(torrent: ParsedTorrent, selected_indices: list[int] | None) -> list[int]:
    """Return ordered list of piece indices covering chosen files."""
    if not selected_indices:
        return list(range(len(torrent.pieces)))
    selected_set = set(selected_indices)
    piece_set: set[int] = set()
    for f in torrent.files:
        if f.index not in selected_set or f.length == 0:
            continue
        first_piece = f.offset // torrent.piece_length
        last_piece = (f.offset + f.length - 1) // torrent.piece_length
        for p in range(first_piece, min(last_piece + 1, len(torrent.pieces))):
            piece_set.add(p)
    return sorted(piece_set)


def order_pieces_for_streaming(pieces: list[int], sequential: bool = True) -> list[int]:
    """For Watch-While-Downloading: prioritize first & last pieces (moov atom) then sequential order."""
    if not pieces or not sequential or len(pieces) <= 3:
        return list(pieces)
    head = pieces[:2]
    tail = [pieces[-1]]
    body = pieces[2:-1]
    return head + tail + body


class TorrentSession:
    """Asyncio BitTorrent / Magnet session supporting HTTP+UDP trackers, BEP-9 metadata, selective files, and sequential streaming."""

    def __init__(
        self,
        save_dir: Path,
        magnet_or_path: str,
        selected_files: list[int] | None = None,
        sequential: bool = True,
    ) -> None:
        self.save_dir = save_dir
        self.save_dir.mkdir(parents=True, exist_ok=True)
        self.selected_files = selected_files
        self.sequential = sequential
        self.peer_id = b"-KS1000-" + os.urandom(12)
        self.peers: list[tuple[str, int]] = []
        self.torrent: ParsedTorrent | None = None
        self.magnet_meta: dict[str, Any] | None = None
        self.completed_pieces: set[int] = set()
        self.downloaded_bytes: int = 0
        self.speed_bps: float = 0.0
        self.status: str = "queued"
        self.error: str | None = None
        self._stop = False

        if magnet_or_path.lower().startswith("magnet:"):
            self.magnet_meta = parse_magnet_uri(magnet_or_path)
            self.name = self.magnet_meta["name"]
            self.info_hash_hex = self.magnet_meta["info_hash_hex"]
        else:
            raw = Path(magnet_or_path).read_bytes()
            self.torrent = parse_torrent_bytes(raw)
            self.name = self.torrent.name
            self.info_hash_hex = self.torrent.info_hash_hex

    async def announce_http_tracker(self, tracker_url: str, info_hash: bytes, left: int) -> list[tuple[str, int]]:
        params = {
            "info_hash": info_hash,
            "peer_id": self.peer_id,
            "port": 6881,
            "uploaded": 0,
            "downloaded": self.downloaded_bytes,
            "left": left,
            "compact": 1,
            "event": "started",
        }
        sep = "&" if "?" in tracker_url else "?"
        full = tracker_url + sep + urlencode(params)
        async with AsyncSession() as s:
            r = await s.get(full, timeout=10)
            if r.status_code != 200:
                return []
            decoded = bdecode(r.content)
            peers_blob = decoded.get(b"peers", b"")
            out: list[tuple[str, int]] = []
            if isinstance(peers_blob, bytes):
                for i in range(0, len(peers_blob) - 5, 6):
                    ip = socket.inet_ntoa(peers_blob[i : i + 4])
                    port = struct.unpack(">H", peers_blob[i + 4 : i + 6])[0]
                    if port > 0:
                        out.append((ip, port))
            return out

    async def announce_udp_tracker(self, tracker_url: str, info_hash: bytes, left: int) -> list[tuple[str, int]]:
        parsed = urlparse(tracker_url)
        host, port = parsed.hostname, parsed.port or 80
        if not host:
            return []

        def _sync_udp() -> list[tuple[str, int]]:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(4.0)
            try:
                tx_id = random.randint(0, 0x7FFFFFFF)
                conn_req = struct.pack(">QII", 0x41727101980, 0, tx_id)
                sock.sendto(conn_req, (host, port))
                resp, _ = sock.recvfrom(16)
                if len(resp) < 16:
                    return []
                action, rtx, conn_id = struct.unpack(">IIQ", resp[:16])
                if action != 0 or rtx != tx_id:
                    return []
                tx2 = random.randint(0, 0x7FFFFFFF)
                ann_req = struct.pack(
                    ">QII20s20sQQQIIIiH",
                    conn_id,
                    1,
                    tx2,
                    info_hash,
                    self.peer_id,
                    self.downloaded_bytes,
                    left,
                    0,
                    2,
                    0,
                    random.randint(0, 0x7FFFFFFF),
                    50,
                    6881,
                )
                sock.sendto(ann_req, (host, port))
                ann_resp, _ = sock.recvfrom(4096)
                if len(ann_resp) < 20:
                    return []
                out: list[tuple[str, int]] = []
                peers_data = ann_resp[20:]
                for i in range(0, len(peers_data) - 5, 6):
                    ip = socket.inet_ntoa(peers_data[i : i + 4])
                    p = struct.unpack(">H", peers_data[i + 4 : i + 6])[0]
                    if p > 0:
                        out.append((ip, p))
                return out
            finally:
                sock.close()

        return await asyncio.to_thread(_sync_udp)

    async def discover_peers(self) -> list[tuple[str, int]]:
        info_hash = self.torrent.info_hash if self.torrent else self.magnet_meta["info_hash"]
        trackers = self.torrent.trackers if self.torrent else self.magnet_meta["trackers"]
        left = self.torrent.total_length if self.torrent else 1024 * 1024
        found: list[tuple[str, int]] = []
        for tr in trackers[:8]:
            try:
                if tr.startswith("http"):
                    found.extend(await self.announce_http_tracker(tr, info_hash, left))
                elif tr.startswith("udp://"):
                    found.extend(await self.announce_udp_tracker(tr, info_hash, left))
            except Exception:
                continue
        dedup = list(dict.fromkeys(found))
        self.peers = dedup
        return dedup

    def stop(self) -> None:
        self._stop = True
        self.status = "paused"

    def resume(self) -> None:
        self._stop = False
        self.status = "queued"

    async def _fetch_magnet_metadata_from_peer(self, ip: str, port: int, info_hash: bytes) -> ParsedTorrent | None:
        """Fetch raw torrent info dictionary from a peer via BEP-10 Extended + BEP-9 ut_metadata."""
        reader: asyncio.StreamReader | None = None
        writer: asyncio.StreamWriter | None = None
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout=5.0)
            reserved = b"\x00\x00\x00\x00\x00\x10\x00\x00"  # BEP-10 extension bit
            hs = b"\x13BitTorrent protocol" + reserved + info_hash + self.peer_id
            writer.write(hs)
            await writer.drain()
            peer_hs = await asyncio.wait_for(reader.readexactly(68), timeout=5.0)
            if peer_hs[:20] != b"\x13BitTorrent protocol" or peer_hs[28:48] != info_hash:
                return None
            if (peer_hs[25] & 0x10) == 0:
                return None

            ext_hs = bencode({b"m": {b"ut_metadata": 1}})
            writer.write(struct.pack(">IBB", 2 + len(ext_hs), 20, 0) + ext_hs)
            await writer.drain()

            peer_ut_id: int | None = None
            meta_size = 0
            pieces_data: dict[int, bytes] = {}
            total_pieces = 0
            deadline = time.monotonic() + 12.0

            while time.monotonic() < deadline and not self._stop:
                len_hdr = await asyncio.wait_for(reader.readexactly(4), timeout=5.0)
                msg_len = struct.unpack(">I", len_hdr)[0]
                if msg_len == 0:
                    continue
                payload = await asyncio.wait_for(reader.readexactly(msg_len), timeout=6.0)
                if payload[0] != 20 or len(payload) < 2:
                    continue
                ext_id = payload[1]
                body = payload[2:]
                if ext_id == 0:
                    d = bdecode(body)
                    m_dict = d.get(b"m", {})
                    peer_ut_id = int(m_dict.get(b"ut_metadata", 0))
                    meta_size = int(d.get(b"metadata_size", 0))
                    if peer_ut_id > 0 and meta_size > 0:
                        total_pieces = (meta_size + 16383) // 16384
                        for p in range(total_pieces):
                            req = bencode({b"msg_type": 0, b"piece": p})
                            writer.write(struct.pack(">IBB", 2 + len(req), 20, peer_ut_id) + req)
                        await writer.drain()
                elif ext_id == 1:
                    # BEP-9 response: bencoded dict immediately followed by raw piece bytes
                    dict_val, off = _bdecode_at(body, 0)
                    if isinstance(dict_val, dict) and dict_val.get(b"msg_type") == 1:
                        p_idx = int(dict_val.get(b"piece", -1))
                        pieces_data[p_idx] = body[off:]
                        if total_pieces > 0 and len(pieces_data) >= total_pieces:
                            raw_info = b"".join(pieces_data[i] for i in range(total_pieces))[:meta_size]
                            if hashlib.sha1(raw_info).digest() == info_hash:
                                meta_wrap = bencode({b"info": bdecode(raw_info)})
                                parsed = parse_torrent_bytes(meta_wrap)
                                parsed.trackers = list(self.magnet_meta.get("trackers", []) if self.magnet_meta else [])
                                return parsed
                            return None
            return None
        except Exception:
            return None
        finally:
            if writer:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass

    def piece_path_mapping(self) -> list[dict[str, Any]]:
        if not self.torrent:
            return []
        target_pieces = compute_selected_pieces(self.torrent, self.selected_files)
        ordered = order_pieces_for_streaming(target_pieces, self.sequential)
        return [{"piece": p, "done": p in self.completed_pieces} for p in ordered]

    async def _download_piece_from_peer(
        self,
        ip: str,
        port: int,
        piece_idx: int,
        piece_len: int,
        expected_sha1: bytes,
        info_hash: bytes,
    ) -> bytes | None:
        reader: asyncio.StreamReader | None = None
        writer: asyncio.StreamWriter | None = None
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout=5.0)
            # BEP-3 Handshake
            hs = b"\x13BitTorrent protocol" + b"\x00" * 8 + info_hash + self.peer_id
            writer.write(hs)
            await writer.drain()
            peer_hs = await asyncio.wait_for(reader.readexactly(68), timeout=5.0)
            if peer_hs[:20] != b"\x13BitTorrent protocol" or peer_hs[28:48] != info_hash:
                return None

            # Send interested (id=2)
            writer.write(struct.pack(">IB", 1, 2))
            await writer.drain()

            choked = True
            deadline = time.monotonic() + 12.0
            buf = bytearray(piece_len)
            received_offsets: set[int] = set()
            requested = False

            while time.monotonic() < deadline and not self._stop:
                len_hdr = await asyncio.wait_for(reader.readexactly(4), timeout=5.0)
                msg_len = struct.unpack(">I", len_hdr)[0]
                if msg_len == 0:
                    continue
                payload = await asyncio.wait_for(reader.readexactly(msg_len), timeout=8.0)
                msg_id = payload[0]
                if msg_id == 1:  # unchoke
                    choked = False
                    if not requested:
                        requested = True
                        block_sz = 16384
                        for off in range(0, piece_len, block_sz):
                            req_sz = min(block_sz, piece_len - off)
                            writer.write(struct.pack(">IBIII", 13, 6, piece_idx, off, req_sz))
                        await writer.drain()
                elif msg_id == 0:  # choke
                    choked = True
                elif msg_id == 7:  # piece
                    p_idx, begin = struct.unpack(">II", payload[1:9])
                    block = payload[9:]
                    if p_idx == piece_idx and begin + len(block) <= piece_len:
                        buf[begin : begin + len(block)] = block
                        for off in range(begin, begin + len(block), 16384):
                            received_offsets.add(off)
                        if sum(min(16384, piece_len - o) for o in received_offsets) >= piece_len:
                            data = bytes(buf)
                            if hashlib.sha1(data).digest() == expected_sha1:
                                return data
                            return None
            return None
        except Exception:
            return None
        finally:
            if writer:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass

    def _safe_target(self, rel_path: str, multi_file: bool) -> Path:
        assert self.torrent is not None
        base = self.save_dir.resolve()
        clean_parts: list[str] = []
        if multi_file:
            root_seg = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (self.torrent.name or "torrent").strip()).strip(". ")
            if root_seg and root_seg not in (".", ".."):
                clean_parts.append(root_seg)
        for seg in re.split(r"[\\/]+", rel_path):
            s = re.sub(r'[<>:"|?*\x00-\x1f]', "_", seg).strip()
            if not s or s in (".", ".."):
                continue
            clean_parts.append(s)
        if not clean_parts:
            clean_parts.append("torrent_payload.bin")
        target = base.joinpath(*clean_parts).resolve()
        if os.path.commonpath([str(base), str(target)]) != str(base):
            raise ValueError(f"Unsafe torrent file path escaped save_dir: {rel_path}")
        return target

    def _write_piece_to_files(self, piece_idx: int, data: bytes) -> None:
        assert self.torrent is not None
        piece_start = piece_idx * self.torrent.piece_length
        piece_end = piece_start + len(data)
        selected_set = set(self.selected_files) if self.selected_files else None
        multi_file = len(self.torrent.files) > 1

        for f in self.torrent.files:
            if selected_set is not None and f.index not in selected_set:
                continue
            f_start = f.offset
            f_end = f.offset + f.length
            ov_start = max(piece_start, f_start)
            ov_end = min(piece_end, f_end)
            if ov_start < ov_end:
                target = self._safe_target(f.path, multi_file)
                target.parent.mkdir(parents=True, exist_ok=True)
                mode = "r+b" if target.exists() else "w+b"
                with open(target, mode) as fh:
                    fh.seek(ov_start - f_start)
                    fh.write(data[ov_start - piece_start : ov_end - piece_start])

    async def start(self) -> None:
        self.status = "downloading"
        try:
            peers = await self.discover_peers()
            if not self.torrent and self.magnet_meta and peers:
                self.status = "fetching_metadata"
                for ip, port in peers[:6]:
                    if self._stop:
                        return
                    resolved = await self._fetch_magnet_metadata_from_peer(ip, port, self.magnet_meta["info_hash"])
                    if resolved is not None:
                        self.torrent = resolved
                        self.name = resolved.name
                        break
            if not self.torrent:
                self.status = "waiting_peers" if not peers else "metadata_pending"
                return
            pieces = order_pieces_for_streaming(compute_selected_pieces(self.torrent, self.selected_files), self.sequential)
            if not peers:
                self.status = "waiting_peers"
                return
            for p_idx in pieces:
                if self._stop:
                    break
                if p_idx in self.completed_pieces:
                    continue
                is_last = p_idx == len(self.torrent.pieces) - 1
                p_len = (self.torrent.total_length - p_idx * self.torrent.piece_length) if is_last else self.torrent.piece_length
                expected = self.torrent.pieces[p_idx]
                for ip, port in peers[:6]:
                    data = await self._download_piece_from_peer(ip, port, p_idx, p_len, expected, self.torrent.info_hash)
                    if data is not None:
                        await asyncio.to_thread(self._write_piece_to_files, p_idx, data)
                        self.completed_pieces.add(p_idx)
                        self.downloaded_bytes += len(data)
                        break
            if len(self.completed_pieces) == len(pieces):
                self.status = "completed"
            elif not self._stop:
                self.status = "partial" if self.completed_pieces else "waiting_peers"
        except Exception as exc:
            self.error = str(exc)
            self.status = "error"

    def to_dict(self) -> dict[str, Any]:
        return {
            "info_hash": self.info_hash_hex,
            "name": self.name,
            "status": self.status,
            "error": self.error,
            "total_bytes": self.torrent.total_length if self.torrent else 0,
            "downloaded_bytes": self.downloaded_bytes,
            "peers_count": len(self.peers),
            "sequential": self.sequential,
            "files": [
                {
                    "index": f.index,
                    "path": f.path,
                    "length": f.length,
                    "selected": (self.selected_files is None) or (f.index in self.selected_files),
                }
                for f in (self.torrent.files if self.torrent else [])
            ],
            "completed_pieces": len(self.completed_pieces),
            "total_pieces": len(self.torrent.pieces) if self.torrent else 0,
        }
