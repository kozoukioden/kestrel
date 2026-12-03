"""Base Extractor contract for Kestrel site plugins."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ExtractedAsset:
    url: str
    filename: str
    media_type: str = "video"
    headers: dict[str, str] = field(default_factory=dict)
    thumbnail_url: str | None = None
    expected_sha256: str | None = None
    extra_meta: dict[str, Any] = field(default_factory=dict)


class BaseExtractor:
    """Drop any .py file subclassing BaseExtractor into core/extractors/ for automatic hot-reload."""

    name: str = "base"
    priority: int = 100
    domains: tuple[str, ...] = ()

    def can_handle(self, url: str) -> bool:
        low = url.lower()
        return any(d in low for d in self.domains)

    async def extract(self, url: str, headers: dict[str, str] | None = None) -> list[ExtractedAsset]:
        raise NotImplementedError
