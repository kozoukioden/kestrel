"""Universal 1800+ site fallback extractor powered by in-process yt-dlp."""

from __future__ import annotations

import asyncio
from typing import Any

import yt_dlp

from core.extractors.base import BaseExtractor, ExtractedAsset


class YtDlpUniversalExtractor(BaseExtractor):
    name = "ytdlp_universal"
    priority = 900
    domains = ()

    def can_handle(self, url: str) -> bool:
        low = url.lower()
        return low.startswith(("http://", "https://")) and not any(
            low.endswith(ext) for ext in (".zip", ".rar", ".7z", ".exe", ".msi", ".iso", ".pdf", ".mp4", ".mkv")
        )

    async def extract(self, url: str, headers: dict[str, str] | None = None) -> list[ExtractedAsset]:
        def _run() -> list[ExtractedAsset]:
            opts: dict[str, Any] = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True}
            if headers:
                opts["http_headers"] = headers
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if not info:
                    return []
                best_url = info.get("url")
                ext = info.get("ext") or "mp4"
                if not best_url and info.get("formats"):
                    fmts = [f for f in info["formats"] if f.get("url")]
                    fmts.sort(key=lambda f: (f.get("height") or 0, f.get("tbr") or 0), reverse=True)
                    if fmts:
                        best_url = fmts[0]["url"]
                        ext = fmts[0].get("ext") or ext
                if not best_url:
                    return []
                title = (info.get("title") or "video").strip()
                return [
                    ExtractedAsset(
                        url=best_url,
                        filename=f"{title}.{ext}",
                        media_type="video",
                        headers=headers or {},
                        thumbnail_url=info.get("thumbnail"),
                        extra_meta={"extractor": info.get("extractor_key"), "title": title},
                    )
                ]

        return await asyncio.to_thread(_run)
