"""Local HTTP 206 Range Streaming Proxy for Instant Stream-While-Downloading playback."""

from __future__ import annotations

import asyncio
import mimetypes
import re
from pathlib import Path
from typing import AsyncIterator, Callable

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse


async def serve_stream_range(
    request: Request,
    file_path: Path,
    total_bytes: int,
    is_completed: bool,
    on_seek_offset: Callable[[int], None] | None = None,
    is_offset_ready: Callable[[int], bool] | None = None,
) -> StreamingResponse:
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Stream backing file not yet created")

    actual_size = file_path.stat().st_size
    size = max(total_bytes, actual_size)
    if size <= 0:
        raise HTTPException(status_code=416, detail="Stream size not yet known")

    range_header = request.headers.get("range")
    start = 0
    end = size - 1
    status_code = 200

    if range_header:
        m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
        if m:
            if not m.group(1) and m.group(2):
                suffix_len = int(m.group(2))
                start = max(0, size - suffix_len)
                end = size - 1
            else:
                if m.group(1):
                    start = int(m.group(1))
                if m.group(2):
                    end = min(size - 1, int(m.group(2)))
                else:
                    end = min(size - 1, start + 1024 * 1024 - 1)
            status_code = 206

    if start >= size or end < start:
        raise HTTPException(status_code=416, detail="Requested range not satisfiable")

    if on_seek_offset:
        on_seek_offset(start)

    content_length = (end - start) + 1
    mime, _ = mimetypes.guess_type(file_path.name)
    mime = mime or "video/mp4"

    async def _stream() -> AsyncIterator[bytes]:
        chunk_sz = 65536
        pos = start
        with open(file_path, "rb") as fh:
            while pos <= end:
                to_read = min(chunk_sz, (end - pos) + 1)
                if not is_completed:
                    waited = 0
                    while waited < 150:
                        ready = is_offset_ready(pos) if is_offset_ready else (pos < file_path.stat().st_size)
                        if ready:
                            break
                        await asyncio.sleep(0.1)
                        waited += 1
                fh.seek(pos)
                data = fh.read(to_read)
                if not data:
                    break
                pos += len(data)
                yield data

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(content_length),
        "Content-Type": mime,
    }
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"

    return StreamingResponse(_stream(), status_code=status_code, headers=headers, media_type=mime)
