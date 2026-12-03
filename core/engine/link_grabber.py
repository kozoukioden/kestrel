"""LinkGrabber, Copy-as-cURL / HAR parser, and multi-format Archive Auto-Extractor."""

from __future__ import annotations

import asyncio
import json
import re
import shlex
import subprocess
import tarfile
import zipfile
from pathlib import Path
from typing import Any

from core.config import SEVEN_ZIP_BIN, UNRAR_BIN
from core.database import Database
from core.engine.tunnel import AdaptiveTunnelResolver
from core.engine.work_stealing import extract_filename_from_headers_or_url

_URL_RE = re.compile(r"https?://[^\s<>'\"\)\]]+|magnet:\?xt=urn:btih:[^\s<>'\"]+", re.I)


def parse_curl_command(curl_text: str) -> dict[str, Any]:
    """Parse bash/cmd/PowerShell 'Copy as cURL' into structured URL, method, headers, and body."""
    cleaned = curl_text.strip()
    # Normalize line continuations across bash (\), cmd (^), powershell (`)
    cleaned = re.sub(r"\s*[\\^`]\r?\n\s*", " ", cleaned)
    cleaned = cleaned.replace("^%", "%").replace('^"', '"')

    try:
        tokens = shlex.split(cleaned, posix=True)
    except ValueError:
        tokens = cleaned.split()

    url = ""
    method = "GET"
    headers: dict[str, str] = {}
    data_parts: list[str] = []

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if i == 0 and tok.lower() in ("curl", "curl.exe"):
            i += 1
            continue
        if tok in ("-X", "--request") and i + 1 < len(tokens):
            method = tokens[i + 1].upper()
            i += 2
            continue
        if tok in ("-H", "--header") and i + 1 < len(tokens):
            hdr = tokens[i + 1]
            if ":" in hdr:
                k, v = hdr.split(":", 1)
                headers[k.strip()] = v.strip()
            i += 2
            continue
        if tok in ("-b", "--cookie") and i + 1 < len(tokens):
            headers["Cookie"] = tokens[i + 1]
            i += 2
            continue
        if tok in ("-A", "--user-agent") and i + 1 < len(tokens):
            headers["User-Agent"] = tokens[i + 1]
            i += 2
            continue
        if tok in ("-e", "--referer") and i + 1 < len(tokens):
            headers["Referer"] = tokens[i + 1]
            i += 2
            continue
        if tok in ("-d", "--data", "--data-raw", "--data-binary", "--data-urlencode") and i + 1 < len(tokens):
            data_parts.append(tokens[i + 1])
            if method == "GET":
                method = "POST"
            i += 2
            continue
        if tok == "--url" and i + 1 < len(tokens):
            url = tokens[i + 1]
            i += 2
            continue
        if tok.startswith(("http://", "https://")) and not url:
            url = tok
        i += 1

    if not url:
        m = _URL_RE.search(curl_text)
        if m:
            url = m.group(0)
    if not url:
        raise ValueError("Could not extract URL from cURL command")

    return {
        "url": url,
        "method": method,
        "headers": headers,
        "body": "&".join(data_parts) if data_parts else None,
        "filename": extract_filename_from_headers_or_url(url, {}),
    }


def parse_har_json(har_text: str) -> list[dict[str, Any]]:
    data = json.loads(har_text)
    entries = data.get("log", {}).get("entries", [])
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ent in entries:
        req = ent.get("request") or {}
        url = req.get("url", "")
        if not url.startswith(("http://", "https://")) or url in seen:
            continue
        seen.add(url)
        hdrs = {
            h["name"]: h["value"]
            for h in req.get("headers", [])
            if h.get("name") and not h["name"].startswith(":")
        }
        resp = ent.get("response") or {}
        mime = (resp.get("content") or {}).get("mimeType", "")
        size = int((resp.get("content") or {}).get("size") or 0)
        results.append(
            {
                "url": url,
                "method": req.get("method", "GET"),
                "headers": hdrs,
                "mime_type": mime,
                "size_bytes": max(0, size),
                "filename": extract_filename_from_headers_or_url(url, {}),
            }
        )
    return results


def extract_links_from_raw(raw_input: str) -> list[dict[str, Any]]:
    stripped = raw_input.strip()
    if stripped.lower().startswith("curl "):
        parsed = parse_curl_command(stripped)
        return [{**parsed, "source_kind": "curl"}]
    if stripped.startswith("{") and '"log"' in stripped[:200]:
        try:
            har_items = parse_har_json(stripped)
            if har_items:
                return [{**x, "source_kind": "har"} for x in har_items]
        except Exception:
            pass

    urls = list(dict.fromkeys(_URL_RE.findall(raw_input)))
    return [
        {
            "url": u,
            "headers": {},
            "filename": extract_filename_from_headers_or_url(u, {}),
            "source_kind": "torrent" if u.lower().startswith("magnet:") else "direct",
        }
        for u in urls
    ]


async def grab_and_probe_links(
    raw_input: str,
    tunnel: AdaptiveTunnelResolver,
    probe_online: bool = True,
) -> list[dict[str, Any]]:
    items = extract_links_from_raw(raw_input)
    if not probe_online or not items:
        return items

    sem = asyncio.Semaphore(6)

    async def _probe_one(item: dict[str, Any]) -> dict[str, Any]:
        u = item["url"]
        if u.lower().startswith("magnet:"):
            return {**item, "online": True, "size_bytes": 0, "mime_type": "application/x-bittorrent"}
        async with sem:
            try:
                p = await tunnel.probe(u, headers=item.get("headers"))
                fname = item.get("filename") or "download.bin"
                if fname == "download.bin" or "content-disposition" in p.headers:
                    fname = extract_filename_from_headers_or_url(p.final_url, p.headers)
                return {
                    **item,
                    "final_url": p.final_url,
                    "filename": fname,
                    "size_bytes": p.total_bytes,
                    "online": p.status_code < 400,
                    "status_code": p.status_code,
                    "mime_type": p.headers.get("content-type", "application/octet-stream").split(";")[0],
                    "tunnel_tier": p.tunnel_tier.value,
                }
            except Exception as exc:
                return {**item, "online": False, "error": str(exc), "size_bytes": 0}

    return list(await asyncio.gather(*(_probe_one(it) for it in items)))


def _is_archive_path(path: Path) -> bool:
    low = path.name.lower()
    if low.endswith((".zip", ".rar", ".7z", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2")):
        return True
    if re.search(r"\.(part\d+\.rar|7z\.\d{3}|zip\.\d{3})$", low):
        # Only trigger on part1 / .001 so multi-part archives aren't extracted multiple times
        return bool(re.search(r"\.(part0*1\.rar|001)$", low))
    return False


def auto_extract_archive_sync(archive_path: Path, db: Database, delete_after: bool = False) -> Path | None:
    if not archive_path.exists() or not _is_archive_path(archive_path):
        return None
    out_dir = archive_path.parent / archive_path.stem.replace(".tar", "")
    out_dir.mkdir(parents=True, exist_ok=True)
    passwords = [p["password"] for p in db.list_passwords()] + [""]
    low = archive_path.name.lower()

    # Try native Python zipfile for standard unencrypted/zipcrypto zips first
    if low.endswith(".zip"):
        for pwd in passwords:
            try:
                with zipfile.ZipFile(archive_path, "r") as zf:
                    zf.extractall(out_dir, pwd=pwd.encode("utf-8") if pwd else None)
                if delete_after:
                    archive_path.unlink(missing_ok=True)
                return out_dir
            except Exception:
                continue

    if low.endswith((".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2")):
        with tarfile.open(archive_path, "r:*") as tf:
            tf.extractall(out_dir, filter="data")
        if delete_after:
            archive_path.unlink(missing_ok=True)
        return out_dir

    if low.endswith(".rar") or ".part" in low:
        tool = UNRAR_BIN or SEVEN_ZIP_BIN
        if tool and "unrar" in tool.lower():
            for pwd in passwords:
                p_flag = f"-p{pwd}" if pwd else "-p-"
                proc = subprocess.run(
                    [tool, "x", "-o+", p_flag, str(archive_path), str(out_dir) + "\\"],
                    capture_output=True,
                    stdin=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if proc.returncode == 0:
                    if delete_after:
                        archive_path.unlink(missing_ok=True)
                    return out_dir

    if SEVEN_ZIP_BIN:
        for pwd in passwords:
            cmd = [SEVEN_ZIP_BIN, "x", "-y", f"-o{out_dir}", f"-p{pwd}" if pwd else "-p", str(archive_path)]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0:
                if delete_after:
                    archive_path.unlink(missing_ok=True)
                return out_dir

    raise RuntimeError(f"Failed to extract archive {archive_path.name} (check password vault or archiver binary)")


async def auto_extract_archive(archive_path: Path, db: Database, delete_after: bool = False) -> Path | None:
    return await asyncio.to_thread(auto_extract_archive_sync, archive_path, db, delete_after)
