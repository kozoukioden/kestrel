"""GitHub Releases Extractor with automatic SHA-256 checksum sidecar matching."""

from __future__ import annotations

import re

from curl_cffi.requests import AsyncSession

from core.extractors.base import BaseExtractor, ExtractedAsset


class GitHubReleaseExtractor(BaseExtractor):
    name = "github_release"
    priority = 15
    domains = ("github.com",)

    def can_handle(self, url: str) -> bool:
        return bool(re.search(r"github\.com/[^/]+/[^/]+/releases", url, re.I))

    async def extract(self, url: str, headers: dict[str, str] | None = None) -> list[ExtractedAsset]:
        m = re.search(r"github\.com/([^/]+)/([^/]+)/releases(?:/tag/([^/?#]+))?", url, re.I)
        if not m:
            return []
        owner, repo, tag = m.group(1), m.group(2), m.group(3)
        api_url = (
            f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}"
            if tag
            else f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
        )
        req_hdrs = {"Accept": "application/vnd.github+json", **(headers or {})}
        async with AsyncSession(impersonate="chrome131") as session:
            r = await session.get(api_url, headers=req_hdrs, timeout=15)
            if r.status_code != 200:
                return []
            rel = r.json()
            assets = rel.get("assets") or []
            checksums: dict[str, str] = {}
            for a in assets:
                aname = (a.get("name") or "").lower()
                if "sha256" in aname or "checksum" in aname:
                    try:
                        cr = await session.get(a["browser_download_url"], timeout=10)
                        if cr.status_code == 200:
                            for line in cr.text.splitlines():
                                parts = line.strip().split()
                                if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
                                    checksums[parts[-1].lstrip("*")] = parts[0].lower()
                    except Exception:
                        pass

            out: list[ExtractedAsset] = []
            for a in assets:
                name = a.get("name") or "asset.bin"
                dl = a.get("browser_download_url")
                if not dl:
                    continue
                out.append(
                    ExtractedAsset(
                        url=dl,
                        filename=name,
                        media_type="file",
                        expected_sha256=checksums.get(name),
                        extra_meta={"tag": rel.get("tag_name"), "size": a.get("size")},
                    )
                )
            return out
