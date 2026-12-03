"""Watchdog hot-reload plugin loader for core/extractors/*.py."""

from __future__ import annotations

import importlib.util
import inspect
import sys
import threading
import time
from pathlib import Path
from typing import Any

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from core.config import EXTRACTORS_DIR
from core.extractors.base import BaseExtractor


class _ExtractorReloadHandler(FileSystemEventHandler):
    def __init__(self, loader: "ExtractorLoader") -> None:
        self.loader = loader
        self._last_trigger = 0.0

    def _trigger(self) -> None:
        now = time.monotonic()
        if now - self._last_trigger < 0.25:
            return
        self._last_trigger = now
        self.loader.reload_all()

    def on_modified(self, event: Any) -> None:
        if not event.is_directory and str(event.src_path).endswith(".py"):
            self._trigger()

    def on_created(self, event: Any) -> None:
        if not event.is_directory and str(event.src_path).endswith(".py"):
            self._trigger()

    def on_deleted(self, event: Any) -> None:
        if not event.is_directory and str(event.src_path).endswith(".py"):
            self._trigger()


class ExtractorLoader:
    """Dynamically loads and hot-reloads BaseExtractor subclasses from disk."""

    def __init__(self, extractors_dir: Path | None = None) -> None:
        self.extractors_dir = (extractors_dir or EXTRACTORS_DIR).resolve()
        self._lock = threading.RLock()
        self._plugins: list[BaseExtractor] = []
        self._observer: Observer | None = None
        self.last_reloaded_at: float = 0.0
        self.load_errors: dict[str, str] = {}
        self.reload_all()

    def start_watching(self) -> None:
        if self._observer is not None:
            return
        self.extractors_dir.mkdir(parents=True, exist_ok=True)
        obs = Observer()
        obs.schedule(_ExtractorReloadHandler(self), str(self.extractors_dir), recursive=False)
        obs.daemon = True
        obs.start()
        self._observer = obs

    def stop_watching(self) -> None:
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=2.0)
            self._observer = None

    def reload_all(self) -> list[BaseExtractor]:
        with self._lock:
            loaded: list[BaseExtractor] = []
            errors: dict[str, str] = {}
            if not self.extractors_dir.exists():
                self._plugins = []
                self.load_errors = {}
                return loaded

            for py_file in sorted(self.extractors_dir.glob("*.py")):
                if py_file.name in ("__init__.py", "base.py", "loader.py") or py_file.name.startswith("_"):
                    continue
                mod_name = f"kestrel_plugin_{py_file.stem}"
                try:
                    spec = importlib.util.spec_from_file_location(mod_name, str(py_file))
                    if spec is None or spec.loader is None:
                        continue
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[mod_name] = mod
                    spec.loader.exec_module(mod)
                    for _, obj in inspect.getmembers(mod, inspect.isclass):
                        if issubclass(obj, BaseExtractor) and obj is not BaseExtractor:
                            inst = obj()
                            setattr(inst, "_source_file", py_file.name)
                            loaded.append(inst)
                except Exception as exc:
                    errors[py_file.name] = str(exc)

            loaded.sort(key=lambda p: p.priority)
            self._plugins = loaded
            self.load_errors = errors
            self.last_reloaded_at = time.time()
            return loaded

    def list_plugins(self) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            seen_files: set[str] = set()
            for p in self._plugins:
                fname = getattr(p, "_source_file", f"{p.name}.py")
                seen_files.add(fname)
                out.append(
                    {
                        "name": p.name,
                        "priority": p.priority,
                        "domains": list(p.domains),
                        "file": fname,
                        "error": self.load_errors.get(fname, None),
                    }
                )
            for fname, err in sorted(self.load_errors.items()):
                if fname not in seen_files:
                    out.append(
                        {
                            "name": fname.removesuffix(".py"),
                            "priority": 999,
                            "domains": [],
                            "file": fname,
                            "error": err,
                        }
                    )
            return out

    def match(self, url: str) -> BaseExtractor | None:
        with self._lock:
            for p in self._plugins:
                try:
                    if p.can_handle(url):
                        return p
                except Exception:
                    continue
        return None
