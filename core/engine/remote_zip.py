"""Remote ZIP X-Ray: inspect multi-GB remote ZIP archives via Range EOCD fetch and selectively extract single files."""

from __future__ import annotations

import os
import struct
import zlib
from pathlib import Path
from typing import Callable, Awaitable

from core.database import Database
from core.engine.tunnel import AdaptiveTunnelResolver
from core.models import RemoteZipInspectResponse, TunnelTier, ZipEntryNode

_EOCD_SIG = b"PK\x05\x06"
_ZIP64_LOCATOR_SIG = b"PK\x06\x07"
_ZIP64_EOCD_SIG = b"PK\x06\x06"
_CD_SIG = b"PK\x01\x02"
_LFH_SIG = b"PK\x03\x04"


def _safe_join(dest_dir: Path, member_path: str) -> Path:
    """Prevent Zip-Slip directory traversal."""
    clean = member_path.replace("\\", "/").lstrip("/")
    target = (dest_dir / clean).resolve()
    base = dest_dir.resolve()
    if os.path.commonpath([str(base), str(target)]) != str(base):
        raise ValueError(f"Unsafe archive entry path rejected: {member_path}")
    return target


async def inspect_remote_zip(
    url: str,
    tunnel: AdaptiveTunnelResolver,
    headers: dict[str, str] | None = None,
    preferred_tier: TunnelTier | None = None,
) -> RemoteZipInspectResponse:
    probe = await tunnel.probe(url, headers=headers, preferred_tier=preferred_tier)
    if probe.status_code >= 400:
        raise RuntimeError(f"Remote ZIP probe failed: HTTP {probe.status_code}")
    if not probe.accept_ranges or probe.total_bytes <= 22:
        raise RuntimeError("Server does not support HTTP Range requests or archive size is unknown")

    total_size = probe.total_bytes
    tail_size = min(total_size, 65536 + 22)
    tail_start = total_size - tail_size
    tail = await tunnel.fetch_range_bytes(probe.final_url, tail_start, total_size - 1, headers=headers, tier=probe.tunnel_tier)
    bytes_fetched = len(tail)

    eocd_pos = tail.rfind(_EOCD_SIG)
    if eocd_pos < 0 or eocd_pos + 22 > len(tail):
        raise RuntimeError("ZIP End of Central Directory signature not found in archive tail")

    _, _, _, _, _, cd_size, cd_offset, _ = struct.unpack("<4sHHHHIIH", tail[eocd_pos : eocd_pos + 22])

    # Handle ZIP64 if standard fields are sentinel 0xFFFFFFFF
    if cd_offset == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
        loc_pos = eocd_pos - 20
        if loc_pos >= 0 and tail[loc_pos : loc_pos + 4] == _ZIP64_LOCATOR_SIG:
            _, _, z64_offset, _ = struct.unpack("<4sIQI", tail[loc_pos : loc_pos + 20])
            z64_buf = await tunnel.fetch_range_bytes(probe.final_url, z64_offset, z64_offset + 55, headers=headers, tier=probe.tunnel_tier)
            bytes_fetched += len(z64_buf)
            if z64_buf[:4] == _ZIP64_EOCD_SIG:
                _, _, _, _, _, _, _, _, cd_size, cd_offset = struct.unpack("<4sQHHIIQQQQ", z64_buf[:56])

    cd_data = await tunnel.fetch_range_bytes(
        probe.final_url,
        cd_offset,
        cd_offset + cd_size - 1,
        headers=headers,
        tier=probe.tunnel_tier,
    )
    bytes_fetched += len(cd_data)

    entries: list[ZipEntryNode] = []
    pos = 0
    total_uncomp = 0
    while pos + 46 <= len(cd_data):
        if cd_data[pos : pos + 4] != _CD_SIG:
            break
        (
            _,
            _ver_made,
            _ver_need,
            _flags,
            comp_method,
            _mod_time,
            _mod_date,
            crc32_val,
            comp_size,
            uncomp_size,
            name_len,
            extra_len,
            comment_len,
            _disk_start,
            _int_attr,
            _ext_attr,
            local_offset,
        ) = struct.unpack("<4sHHHHHHIIIHHHHHII", cd_data[pos : pos + 46])

        name_bytes = cd_data[pos + 46 : pos + 46 + name_len]
        extra_bytes = cd_data[pos + 46 + name_len : pos + 46 + name_len + extra_len]
        pos += 46 + name_len + extra_len + comment_len

        # Parse ZIP64 extra field (0x0001) if needed
        if 0xFFFFFFFF in (comp_size, uncomp_size, local_offset) and extra_bytes:
            ep = 0
            while ep + 4 <= len(extra_bytes):
                eid, esz = struct.unpack("<HH", extra_bytes[ep : ep + 4])
                ep += 4
                if eid == 0x0001:
                    eoff = ep
                    if uncomp_size == 0xFFFFFFFF and eoff + 8 <= ep + esz:
                        uncomp_size = struct.unpack("<Q", extra_bytes[eoff : eoff + 8])[0]
                        eoff += 8
                    if comp_size == 0xFFFFFFFF and eoff + 8 <= ep + esz:
                        comp_size = struct.unpack("<Q", extra_bytes[eoff : eoff + 8])[0]
                        eoff += 8
                    if local_offset == 0xFFFFFFFF and eoff + 8 <= ep + esz:
                        local_offset = struct.unpack("<Q", extra_bytes[eoff : eoff + 8])[0]
                ep += esz

        entry_path = name_bytes.decode("utf-8", errors="replace")
        is_dir = entry_path.endswith("/")
        total_uncomp += uncomp_size
        entries.append(
            ZipEntryNode(
                path=entry_path,
                name=Path(entry_path.rstrip("/")).name or entry_path,
                is_dir=is_dir,
                compressed_size=comp_size,
                uncompressed_size=uncomp_size,
                compression_method=comp_method,
                crc32=f"{crc32_val & 0xFFFFFFFF:08x}",
                local_header_offset=local_offset,
            )
        )

    return RemoteZipInspectResponse(
        url=probe.final_url,
        archive_size=total_size,
        total_uncompressed=total_uncomp,
        entry_count=len(entries),
        bytes_fetched_for_index=bytes_fetched,
        entries=entries,
    )


async def extract_remote_zip_entries(
    url: str,
    selected_paths: list[str],
    dest_dir: Path,
    tunnel: AdaptiveTunnelResolver,
    db: Database,
    headers: dict[str, str] | None = None,
    preferred_tier: TunnelTier | None = None,
    on_progress: Callable[[str, int, int], Awaitable[None]] | None = None,
) -> dict[str, object]:
    """Fetch and inflate ONLY selected entries from a remote ZIP archive."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    meta = await inspect_remote_zip(url, tunnel, headers=headers, preferred_tier=preferred_tier)
    probe = await tunnel.probe(url, headers=headers, preferred_tier=preferred_tier)

    by_path = {e.path: e for e in meta.entries}
    targets: list[ZipEntryNode] = []
    for p in selected_paths:
        if p in by_path:
            targets.append(by_path[p])
        else:
            # Support folder prefix selection
            prefix = p.rstrip("/") + "/"
            targets.extend(e for e in meta.entries if e.path.startswith(prefix) and not e.is_dir)

    if not targets:
        raise RuntimeError("No matching entries found in remote ZIP")

    total_fetched = meta.bytes_fetched_for_index
    extracted_files: list[str] = []

    for idx, entry in enumerate(targets, 1):
        if entry.is_dir:
            (_safe_join(dest_dir, entry.path)).mkdir(parents=True, exist_ok=True)
            continue

        # Local File Header is 30 bytes + variable filename/extra (allocate generous +1024 header margin)
        margin = 1024
        fetch_start = entry.local_header_offset
        fetch_end = min(meta.archive_size - 1, fetch_start + 30 + margin + entry.compressed_size)
        raw = await tunnel.fetch_range_bytes(probe.final_url, fetch_start, fetch_end, headers=headers, tier=probe.tunnel_tier)
        total_fetched += len(raw)

        if len(raw) < 30 or raw[:4] != _LFH_SIG:
            raise RuntimeError(f"Invalid ZIP local header for {entry.path}")
        _, _, _, method, _, _, _, _, _, lfh_name_len, lfh_extra_len = struct.unpack("<4sHHHHHIIIHH", raw[:30])
        data_offset = 30 + lfh_name_len + lfh_extra_len
        needed_end = data_offset + entry.compressed_size
        if len(raw) < needed_end:
            extra_chunk = await tunnel.fetch_range_bytes(
                probe.final_url,
                fetch_start + len(raw),
                fetch_start + needed_end - 1,
                headers=headers,
                tier=probe.tunnel_tier,
            )
            raw += extra_chunk
            total_fetched += len(extra_chunk)

        compressed_payload = raw[data_offset:needed_end]
        if method == 0:
            out_bytes = compressed_payload
        elif method == 8:
            decomp = zlib.decompressobj(-15)
            out_bytes = decomp.decompress(compressed_payload) + decomp.flush()
        else:
            raise RuntimeError(f"Unsupported ZIP compression method {method} for {entry.path}")

        actual_crc = f"{zlib.crc32(out_bytes) & 0xFFFFFFFF:08x}"
        if actual_crc != entry.crc32:
            raise RuntimeError(f"CRC32 mismatch extracting {entry.path}: expected {entry.crc32}, got {actual_crc}")

        out_path = _safe_join(dest_dir, entry.path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(out_bytes)
        extracted_files.append(str(out_path))
        if on_progress:
            await on_progress(entry.path, idx, len(targets))

    saved_bytes = max(0, meta.archive_size - total_fetched)
    db.record_saving(
        "remote_zip",
        f"Extracted {len(extracted_files)} file(s) from {Path(url).name or 'remote.zip'}",
        meta.archive_size,
        total_fetched,
    )
    return {
        "extracted_files": extracted_files,
        "archive_size": meta.archive_size,
        "bytes_fetched": total_fetched,
        "bytes_saved": saved_bytes,
        "savings_percent": round((saved_bytes / meta.archive_size) * 100.0, 2) if meta.archive_size > 0 else 0.0,
    }
