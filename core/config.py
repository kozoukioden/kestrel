"""Runtime configuration and path resolution for Kestrel."""

from __future__ import annotations

import os
import secrets
import shutil
from pathlib import Path


def _default_workspace_root() -> Path:
    env_root = os.environ.get("KESTREL_HOME")
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parent.parent


WORKSPACE_ROOT: Path = _default_workspace_root()
DATA_DIR: Path = Path(os.environ.get("KESTREL_DATA_DIR", str(WORKSPACE_ROOT / "data"))).resolve()
DB_PATH: Path = Path(os.environ.get("KESTREL_DB_PATH", str(DATA_DIR / "kestrel.db"))).resolve()

DEFAULT_DOWNLOAD_DIR: Path = Path(
    os.environ.get(
        "KESTREL_DOWNLOAD_DIR",
        str(Path.home() / "Downloads" / "Kestrel"),
    )
).resolve()

EXTRACTORS_DIR: Path = Path(
    os.environ.get("KESTREL_EXTRACTORS_DIR", str(WORKSPACE_ROOT / "core" / "extractors"))
).resolve()

UI_DIST_DIR: Path = WORKSPACE_ROOT / "ui" / "dist"

HOST: str = os.environ.get("KESTREL_HOST", "127.0.0.1")
PORT: int = int(os.environ.get("KESTREL_PORT", "17920"))

# Ephemeral or persisted LAN pairing token
LAN_TOKEN_FILE: Path = DATA_DIR / "lan_token.txt"


def ensure_directories() -> None:
    """Ensure required runtime directories exist."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DEFAULT_DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    EXTRACTORS_DIR.mkdir(parents=True, exist_ok=True)


def get_or_create_lan_token(rotate: bool = False) -> str:
    """Return a high-entropy token for LAN Mobile Deck pairing."""
    ensure_directories()
    if not rotate and LAN_TOKEN_FILE.exists():
        tok = LAN_TOKEN_FILE.read_text(encoding="utf-8").strip()
        if len(tok) >= 16:
            return tok
    tok = secrets.token_urlsafe(24)
    LAN_TOKEN_FILE.write_text(tok, encoding="utf-8")
    return tok


def find_binary(name: str, extra_candidates: list[str] | None = None) -> str | None:
    """Locate a system tool without failing if absent."""
    found = shutil.which(name)
    if found:
        return found
    for candidate in extra_candidates or []:
        if Path(candidate).exists():
            return candidate
    return None


FFMPEG_BIN: str | None = find_binary("ffmpeg")
FFPROBE_BIN: str | None = find_binary("ffprobe")
SEVEN_ZIP_BIN: str | None = find_binary(
    "7z",
    [
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
        str(Path.home() / "scoop" / "shims" / "7z.exe"),
    ],
)
UNRAR_BIN: str | None = find_binary(
    "unrar",
    [
        r"C:\Program Files\WinRAR\UnRAR.exe",
        r"C:\Program Files (x86)\WinRAR\UnRAR.exe",
    ],
)
NODE_BIN: str | None = find_binary("node", [r"C:\Program Files\nodejs\node.exe"])
