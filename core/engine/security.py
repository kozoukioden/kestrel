"""Pre-Flight Magic-Byte Security Guard, cryptographic hashing, and VirusTotal hash lookup."""

from __future__ import annotations

import asyncio
import hashlib
import zlib
from pathlib import Path

from core.models import SecurityReport

_MAGIC_SIGNATURES: list[tuple[int, bytes, str]] = [
    (0, b"MZ", "pe_executable"),
    (0, b"\x7fELF", "elf_executable"),
    (0, b"\xcf\xfa\xed\xfe", "macho_executable"),
    (0, b"\xfe\xed\xfa\xcf", "macho_executable"),
    (0, b"%PDF-", "pdf"),
    (0, b"PK\x03\x04", "zip_container"),
    (0, b"PK\x05\x06", "zip_container"),
    (0, b"Rar!\x1a\x07", "rar_archive"),
    (0, b"7z\xbc\xaf'\x1c", "7z_archive"),
    (0, b"\x1f\x8b\x08", "gzip_archive"),
    (0, b"\x89PNG\r\n\x1a\n", "png_image"),
    (0, b"\xff\xd8\xff", "jpeg_image"),
    (0, b"GIF87a", "gif_image"),
    (0, b"GIF89a", "gif_image"),
    (0, b"\x1a\x45\xdf\xa3", "matroska_webm"),
    (0, b"ID3", "mp3_audio"),
    (0, b"fLaC", "flac_audio"),
    (0, b"OggS", "ogg_media"),
    (4, b"ftyp", "mp4_mov_media"),
    (0, b"#!/", "script_executable"),
]

_EXECUTABLE_TYPES = {"pe_executable", "elf_executable", "macho_executable", "script_executable"}

_EXT_TO_EXPECTED: dict[str, set[str]] = {
    "exe": {"pe_executable"},
    "dll": {"pe_executable"},
    "scr": {"pe_executable"},
    "msi": {"msi_ole", "zip_container"},
    "pdf": {"pdf"},
    "zip": {"zip_container"},
    "docx": {"zip_container"},
    "xlsx": {"zip_container"},
    "pptx": {"zip_container"},
    "apk": {"zip_container"},
    "jar": {"zip_container"},
    "rar": {"rar_archive"},
    "7z": {"7z_archive"},
    "gz": {"gzip_archive"},
    "png": {"png_image"},
    "jpg": {"jpeg_image"},
    "jpeg": {"jpeg_image"},
    "gif": {"gif_image"},
    "mp4": {"mp4_mov_media"},
    "m4v": {"mp4_mov_media"},
    "mov": {"mp4_mov_media"},
    "m4a": {"mp4_mov_media"},
    "mkv": {"matroska_webm"},
    "webm": {"matroska_webm"},
    "mp3": {"mp3_audio"},
    "flac": {"flac_audio"},
    "ogg": {"ogg_media"},
    "opus": {"ogg_media"},
    "ts": {"mpeg_ts"},
}


def detect_magic_type(header_bytes: bytes) -> str:
    if not header_bytes:
        return "unknown"
    for offset, sig, kind in _MAGIC_SIGNATURES:
        if len(header_bytes) >= offset + len(sig) and header_bytes[offset : offset + len(sig)] == sig:
            return kind
    if len(header_bytes) >= 8 and header_bytes[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "msi_ole"
    if len(header_bytes) >= 4 and header_bytes[:4] == b"RIFF":
        sub = header_bytes[8:12]
        if sub == b"WEBP":
            return "webp_image"
        if sub == b"AVI ":
            return "avi_video"
        if sub == b"WAVE":
            return "wav_audio"
        return "riff_media"
    if len(header_bytes) >= 189 and header_bytes[0] == 0x47 and header_bytes[188] == 0x47:
        return "mpeg_ts"
    if header_bytes[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3_audio"
    stripped = header_bytes.lstrip()
    if stripped.lower().startswith((b"<!doctype html", b"<html")):
        return "html_page"
    if stripped.startswith(b"#EXTM3U"):
        return "hls_playlist"
    if stripped.startswith(b"<?xml") or b"<MPD" in header_bytes[:512]:
        return "xml_or_dash"
    # Check plain ASCII/UTF-8 text
    if all(b in (9, 10, 13) or 32 <= b <= 126 or b >= 128 for b in header_bytes[:128]):
        return "text_or_json"
    return "binary_data"


def inspect_magic_bytes(header_bytes: bytes, filename: str, content_type: str = "") -> SecurityReport:
    """Detect dangerous extension/MIME spoofing from initial 512 bytes."""
    detected = detect_magic_type(header_bytes)
    parts = filename.lower().split(".")
    ext = parts[-1] if len(parts) > 1 else ""
    expected_set = _EXT_TO_EXPECTED.get(ext, set())
    expected_label = next(iter(expected_set), ext or "unknown")

    suspicious = False
    reason = ""

    # Double-extension masquerading like invoice.pdf.exe or photo.jpg.scr
    if len(parts) >= 3 and parts[-1] in {"exe", "scr", "bat", "cmd", "ps1", "vbs", "js", "hta"}:
        if parts[-2] in {"pdf", "doc", "docx", "xls", "xlsx", "jpg", "jpeg", "png", "mp4", "mp3", "txt", "zip"}:
            suspicious = True
            reason = f"Double-extension masquerade detected: .{parts[-2]}.{parts[-1]}"

    # Executable payload pretending to be document, media, image, or archive
    if not suspicious and detected in _EXECUTABLE_TYPES and ext not in {"exe", "dll", "msi", "sh", "bin", "so", "elf", "py", "bat", "cmd", "ps1", ""}:
        suspicious = True
        reason = f"Payload magic bytes indicate '{detected}' while filename claims '.{ext}'"

    # HTML error page pretending to be a binary/video download
    if not suspicious and detected == "html_page" and ext in {"mp4", "mkv", "zip", "rar", "7z", "exe", "iso", "pdf"}:
        suspicious = True
        reason = f"Server returned an HTML error/login page instead of '.{ext}' file"

    return SecurityReport(
        magic_verified=not suspicious,
        detected_type=detected,
        expected_type=expected_label,
        is_suspicious=suspicious,
        reason=reason,
    )


def compute_hashes_sync(file_path: str | Path) -> dict[str, str]:
    sha = hashlib.sha256()
    md5 = hashlib.md5()
    crc = 0
    with open(file_path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            sha.update(chunk)
            md5.update(chunk)
            crc = zlib.crc32(chunk, crc)
    return {
        "sha256": sha.hexdigest(),
        "md5": md5.hexdigest(),
        "crc32": f"{crc & 0xFFFFFFFF:08x}",
    }


async def compute_hashes(file_path: str | Path) -> dict[str, str]:
    return await asyncio.to_thread(compute_hashes_sync, file_path)


async def check_virustotal_hash(sha256: str, api_key: str) -> dict[str, int | str]:
    """Query VirusTotal v3 strictly by SHA-256 hash (no file upload)."""
    if not api_key or not sha256:
        return {"status": "unconfigured", "positives": 0, "total": 0}
    try:
        from curl_cffi.requests import AsyncSession

        async with AsyncSession() as session:
            resp = await session.get(
                f"https://www.virustotal.com/api/v3/files/{sha256}",
                headers={"x-apikey": api_key.strip()},
                timeout=15,
            )
            if resp.status_code == 404:
                return {"status": "unknown_hash", "positives": 0, "total": 0}
            if resp.status_code == 200:
                data = resp.json()
                stats = data.get("data", {}).get("attributes", {}).get("last_analysis_stats", {})
                malicious = int(stats.get("malicious", 0))
                suspicious = int(stats.get("suspicious", 0))
                total = sum(int(v) for v in stats.values() if isinstance(v, int))
                positives = malicious + suspicious
                status = "clean" if positives == 0 else "flagged"
                return {"status": status, "positives": positives, "total": total}
            return {"status": f"http_{resp.status_code}", "positives": 0, "total": 0}
    except Exception as exc:
        return {"status": f"error: {exc}", "positives": 0, "total": 0}
