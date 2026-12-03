"""X / Twitter Extractor supporting status URLs and direct twimg media."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import yt_dlp

from core.extractors.base import BaseExtractor, ExtractedAsset


class TwitterXExtractor(BaseExtractor):
    name = "twitter_x"
    priority = 10
    domains = ("x.com", "twitter.com", "video.twimg.com", "pbs.twimg.com")

    async def extract(self, url: str, headers: dict[str, str] | None = None) -> list[ExtractedAsset]:
        if "video.twimg.com" in url.lower() or "pbs.twimg.com" in url.lower():
            m = re.search(r"/([^/?]+\.(?:mp4|m3u8|jpg|png))", url, re.I)
            fname = m.group(1) if m else "x_media.mp4"
            return [ExtractedAsset(url=url, filename=fname, media_type="hls" if ".m3u8" in fname else "video", headers=headers or {})]

        def _ydl() -> list[ExtractedAsset]:
            opts: dict[str, Any] = {"quiet": True, "no_warnings": True, "skip_download": True}
            if headers:
                opts["http_headers"] = headers
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
                entries = info.get("entries") or [info]
                out: list[ExtractedAsset] = []
                for idx, ent in enumerate(entries, 1):
                    best_u = ent.get("url")
                    fmts = ent.get("formats") or []
                    mp4s = [f for f in fmts if f.get("ext") == "mp4" and f.get("url")]
                    if mp4s:
                        mp4s.sort(key=lambda f: (f.get("height") or 0, f.get("tbr") or 0), reverse=True)
                        best_u = mp4s[0]["url"]
                    if best_u:
                        uploader = ent.get("uploader_id") or ent.get("uploader") or "x_user"
                        vid_id = ent.get("id") or f"clip_{idx}"
                        out.append(
                            ExtractedAsset(
                                url=best_u,
                                filename=f"{uploader}_{vid_id}.mp4",
                                media_type="video",
                                headers=headers or {},
                                thumbnail_url=ent.get("thumbnail"),
                                extra_meta={"author": uploader, "title": ent.get("title") or vid_id},
                            )
                        )
                return out

        return await asyncio.to_thread(_ydl)
