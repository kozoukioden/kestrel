"""Generic high-resolution image gallery & srcset extractor using selectolax."""

from __future__ import annotations

from urllib.parse import urljoin, urlparse

from curl_cffi.requests import AsyncSession
from selectolax.lexbor import LexborHTMLParser

from core.extractors.base import BaseExtractor, ExtractedAsset


def pick_highest_srcset(srcset: str, base_url: str) -> str | None:
    best_url = None
    best_score = -1.0
    for item in srcset.split(","):
        parts = item.strip().split()
        if not parts:
            continue
        u = urljoin(base_url, parts[0])
        score = 1.0
        if len(parts) > 1:
            desc = parts[1].lower()
            if desc.endswith("w") and desc[:-1].isdigit():
                score = float(desc[:-1])
            elif desc.endswith("x"):
                try:
                    score = float(desc[:-1]) * 1000.0
                except ValueError:
                    pass
        if score > best_score:
            best_score = score
            best_url = u
    return best_url


class GenericGalleryExtractor(BaseExtractor):
    name = "generic_gallery"
    priority = 80
    domains = ()

    def can_handle(self, url: str) -> bool:
        return url.lower().startswith(("http://", "https://"))

    async def extract(self, url: str, headers: dict[str, str] | None = None) -> list[ExtractedAsset]:
        async with AsyncSession(impersonate="chrome131") as session:
            r = await session.get(url, headers=headers or {}, timeout=15)
            ctype = r.headers.get("content-type", "").lower()
            if "html" not in ctype:
                return []
            tree = LexborHTMLParser(r.text)
            assets: list[ExtractedAsset] = []
            seen: set[str] = set()
            for img in tree.css("img"):
                src = None
                if ss := img.attributes.get("srcset"):
                    src = pick_highest_srcset(ss, url)
                if not src:
                    src = img.attributes.get("data-src") or img.attributes.get("src")
                if not src:
                    continue
                abs_u = urljoin(url, src)
                if abs_u in seen or abs_u.startswith("data:"):
                    continue
                seen.add(abs_u)
                name = urlparse(abs_u).path.rsplit("/", 1)[-1] or f"image_{len(assets)+1}.jpg"
                assets.append(ExtractedAsset(url=abs_u, filename=name, media_type="image", headers=headers or {}))
            return assets
