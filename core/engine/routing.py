"""Smart Routing Rules, Filename Templates, and URL/SHA-256 Deduplication."""

from __future__ import annotations

import datetime
import fnmatch
import os
import re
from pathlib import Path
from urllib.parse import urlparse

from core.config import DEFAULT_DOWNLOAD_DIR
from core.database import Database


def _match_csv_patterns(value: str, csv_pattern: str) -> bool:
    patterns = [p.strip().lower() for p in csv_pattern.split(",") if p.strip()]
    if not patterns or "*" in patterns:
        return True
    val = value.lower()
    for p in patterns:
        if fnmatch.fnmatch(val, p):
            return True
        if p.startswith("*.") and val == p[2:]:
            return True
    return False


def _sanitize_filename(name: str, default: str = "download.bin") -> str:
    leaf = name.replace("\\", "/").split("/")[-1].strip()
    leaf = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", leaf).strip(". ")
    if not leaf or leaf in (".", ".."):
        return default
    return leaf[:180]


def sanitize_subdir(base_dir: Path, target_subdir: str) -> Path:
    parts = [p for p in re.split(r"[\\/]+", (target_subdir or "").strip()) if p and p not in (".", "..")]
    safe_parts = [re.sub(r'[<>:"|?*\x00-\x1f]', "_", p).strip(". ") for p in parts]
    safe_parts = [p for p in safe_parts if p and p not in (".", "..")]
    candidate = (base_dir.joinpath(*safe_parts) if safe_parts else base_dir).resolve()
    base_res = base_dir.resolve()
    try:
        if os.path.commonpath([str(base_res), str(candidate)]) != str(base_res):
            return base_res
    except ValueError:
        return base_res
    return candidate


def resolve_destination(
    db: Database,
    url: str,
    filename: str,
    explicit_save_dir: str | None = None,
    author: str | None = None,
    title: str | None = None,
) -> tuple[Path, str, str]:
    """Evaluate routing rules and return (resolved_dir, resolved_filename, category)."""
    base_dir = Path(explicit_save_dir or db.get_setting("default_save_dir") or DEFAULT_DOWNLOAD_DIR).resolve()
    safe_name = _sanitize_filename(filename)
    domain = (urlparse(url).hostname or "").lower()
    ext = Path(safe_name).suffix.lstrip(".").lower()

    if explicit_save_dir:
        return base_dir, safe_name, "Custom"

    rules = db.list_routing_rules()
    for rule in rules:
        if not rule.get("enabled", 1):
            continue
        if _match_csv_patterns(domain, rule["domain_pattern"]) and _match_csv_patterns(ext, rule["ext_pattern"]):
            target_dir = sanitize_subdir(base_dir, rule["target_subdir"])
            tpl = rule.get("filename_template") or "{filename}"
            stem = Path(safe_name).stem
            safe_author = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (author or "").strip())
            safe_title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (title or stem).strip())
            rendered = tpl.format(
                filename=safe_name,
                stem=stem,
                ext=ext or "bin",
                domain=domain or "web",
                author=safe_author or "media",
                title=safe_title or stem,
                date=datetime.date.today().isoformat(),
            )
            rendered = re.sub(r"^\s*-\s*", "", rendered).strip()
            if ext and not rendered.lower().endswith(f".{ext}"):
                rendered = f"{rendered}.{ext}"
            rendered = _sanitize_filename(rendered, default=safe_name)
            return target_dir, rendered, rule["name"]

    return base_dir, safe_name, "General"
