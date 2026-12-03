"""Entrypoint for Kestrel Core Engine & API Server."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# Ensure workspace root is on sys.path when invoked as script
_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import uvicorn

from core.api import create_app
from core.config import HOST, PORT
from core.database import Database

app = create_app()


def main() -> None:
    db = Database()
    lan_enabled = db.get_setting("lan_deck_enabled", "0") == "1"
    db.close()
    bind_host = "0.0.0.0" if lan_enabled else os.environ.get("KESTREL_HOST", HOST)
    bind_port = int(os.environ.get("KESTREL_PORT", str(PORT)))
    uvicorn.run(app, host=bind_host, port=bind_port, log_level="warning")


if __name__ == "__main__":
    main()
